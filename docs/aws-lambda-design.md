# AWS Lambda 版 設計ドキュメント

現行の「常時稼働 VM + Caddy + SQLite + asyncio 常駐ポーラー」構成を、**AWS Lambda による
イベント駆動・サーバレス構成**へ改修した。本書はそのアーキテクチャ・データモデル・移行・
コスト・制約をまとめる。

## なぜ変えたか

旧構成は VM（例: Oracle Always Free）に常駐プロセスを置く前提で、以下の運用負荷があった。

- VM のプロビジョニング・OS/依存の保守・アイドル回収対策
- Caddy による証明書取得/更新の運用
- 常駐ポーラーの死活監視

Lambda 化により、運用対象は「2 つの関数 + マネージドサービス」に縮小し、
サーバ管理・証明書運用・常駐監視が不要になる。AWS 無料枠の範囲でほぼ費用ゼロで動く。

## アーキテクチャ

```
                         ┌───────────────────────────┐
[ブラウザ] --HTTPS-->     │ Web Lambda                │
   Function URL          │  FastAPI + Mangum         │
   (AuthType: NONE)      │  ログイン/ダッシュボード  │
                         └───────────┬───────────────┘
                                     │ read/write
                                     v
                         ┌───────────────────────────┐
                         │ DynamoDB                  │
                         │  Users / MonitoredFriends │
                         └───────────┬───────────────┘
                                     ^ read/write
                                     │
[EventBridge Scheduler] --rate()--> ┌───────────────────────────┐
                                    │ Poller Lambda             │
                                    │  poll_once()              │
                                    │  Apex起動をエッジ検出     │
                                    └───────────┬───────────────┘
                                                v
                                       [Discord Webhook] --> 📱
```

2 つのワークロード（リクエスト応答 / 定期ポーリング）を別々の Lambda に分離した。

### Web Lambda（`app.handlers.web.handler`）
- 既存の FastAPI アプリを [`mangum`](https://mangum.io/) でラップし、そのまま Lambda 上で動かす。
- **Lambda Function URL**（`AuthType: NONE`）で直接公開。API Gateway・独自ドメイン・
  Route53・ACM は不要。関数固有の HTTPS ドメイン
  `https://<id>.lambda-url.<region>.on.aws/` が公開 URL になる。
- Steam OpenID の `realm` / `return_to` は、設定 `PUBLIC_BASE_URL` が空なら
  **リクエストの Host から動的生成**する（[app/app/main.py](../app/app/main.py) の `_base_url`）。
  これにより「関数を作らないと URL が分からない／URL を設定しないと関数が動かない」という
  chicken-and-egg を回避している。独自ドメインを前段に置く場合のみ `PUBLIC_BASE_URL` を設定する。

### Poller Lambda（`app.handlers.poller.handler`）
- `poll_once()` を 1 回実行するだけのハンドラ（[app/app/handlers/poller.py](../app/app/handlers/poller.py)）。
- **EventBridge Scheduler**（`ScheduleV2`）が `PollSchedule`（既定 `rate(5 minutes)`）で定期起動する。
  旧構成の `asyncio` 常駐ループ（`poll_loop`）は廃止した。
- `ReservedConcurrentExecutions: 1` によりポーリングの多重実行を防止する
  （エッジ検出の二重通知防止）。
- Steam API コールの集約ロジック（ユニークフレンドを 100 件バッチで一括取得）は不変。
  コール数は「ユーザー数」ではなく「ユニーク監視フレンド数 ÷ 100」に比例する。

### セッション
- 旧来どおり itsdangerous の**署名済み Cookie**（サーバ状態なし）を使う。Lambda のような
  ステートレス実行に最適で、変更は Cookie 保存値を内部 int id から `steam_id` に変えた点のみ。

## データモデル（DynamoDB, プロビジョンド）

SQLite + SQLAlchemy を廃し、boto3 ベースのデータアクセス層 [app/app/repo.py](../app/app/repo.py)
に置き換えた。レコードは plain dataclass で公開し、アプリ側は DynamoDB を意識しない。

### Users テーブル（既定 `apex-notif-users`）
| 属性 | 型 | 説明 |
|------|----|------|
| `steam_id` (PK) | S | SteamID64。合成 int id を廃し自然キーに |
| `persona_name` | S | 表示名 |
| `avatar_url` | S | アバター URL |
| `discord_webhook_url` | S | 通知先 Webhook |
| `poll_enabled` | BOOL | ポーリング対象か |
| `created_at` | S | ISO8601 |

### MonitoredFriends テーブル（既定 `apex-notif-friends`）
| 属性 | 型 | 説明 |
|------|----|------|
| `user_steam_id` (PK) | S | 監視オーナー |
| `friend_steam_id` (SK) | S | フレンド |
| `friend_persona` / `friend_avatar_url` | S | 表示情報 |
| `enabled` | BOOL | 通知 ON/OFF |
| `last_gameid` | S | 直近の観測ゲーム（不在時は属性なし）。エッジ検出に使用 |
| `last_notified_at` | S | 直近通知時刻 |

### アクセスパターン
- ダッシュボード / フレンド同期: `user_steam_id` で **Query**。
- ポーリング: 全ユーザーの enabled フレンド集合が必要 → **Scan + FilterExpression(enabled=true)**。
  現行スケール（ユニークフレンド数百規模）なら毎分の Scan でも FriendsTable の 20 RCU
  （＋バースト）に収まる。テーブルが大きくなり RCU を超えるようになったら、
  `enabled` を PK とする GSI を追加して Scan を Query に置き換えるのが次の最適化。

## IaC（AWS SAM）

[template.yaml](../template.yaml) が全リソースを定義する。

- Parameters: `SteamApiKey` / `SessionSecret`（NoEcho）, `PublicBaseUrl`(任意),
  `PollSchedule`(既定 `rate(5 minutes)`）, `TargetAppId` / `TargetGameName`。
- Resources: `UsersTable`（5 RCU/5 WCU）/ `FriendsTable`（20 RCU/20 WCU）
  （DynamoDB, プロビジョンド。合計 25/25 でアカウント全体の永久無料枠に収める）,
  `WebFunction`（Function URL 付き）, `PollerFunction`（ScheduleV2 + 予約同時実行 1）,
  `WebLogGroup` / `PollerLogGroup`（CloudWatch Logs, 保持 14 日）。
  各関数には `DynamoDBCrudPolicy` を両テーブル分付与。関数名は
  `${AWS::StackName}-web` / `-poller` に固定し、ログ保持を明示制御するため
  対応 LogGroup を `DependsOn` で先行作成する（Lambda 自動作成の無期限ログを避ける）。
- Outputs: `WebFunctionUrl`（公開 URL。デプロイ後にこれを Steam の登録ドメインに使う）。
- リージョンは Lambda 実行時の `AWS_REGION` を自動採用（pydantic-settings が同名の
  設定 `aws_region` に反映）。

秘密情報は初期は SAM Parameter → Lambda 環境変数として渡す。より厳格に運用するなら
**SSM Parameter Store（SecureString）**や Secrets Manager に置き、関数起動時に取得する
方式へ移行できる。

## デプロイ（SAM CLI をローカルに入れない）

`sam` をローカルにインストールせず、SAM CLI 同梱の公式ビルドイメージを使って Docker 内で
ビルド/デプロイする（[deploy/Dockerfile](../deploy/Dockerfile) /
[docker-compose.deploy.yml](../docker-compose.deploy.yml)）。デプロイ自体は CloudFormation/S3 の
API 呼び出しのみで docker-in-docker は不要。

```bash
docker compose -f docker-compose.deploy.yml build          # 初回のみ
docker compose -f docker-compose.deploy.yml run --rm deploy # build + deploy（非対話）
```

`deploy` サービスは [deploy/deploy.sh](../deploy/deploy.sh) を実行し、`sam build` に続けて
`sam deploy` を **非対話**（`--resolve-s3 --no-confirm-changeset --no-fail-on-empty-changeset
--capabilities CAPABILITY_IAM`）で走らせる。パラメータ（`SteamApiKey` / `SessionSecret` /
`PublicBaseUrl` / `PollSchedule` / `TargetAppId` / `TargetGameName`）は `.env` から
`--parameter-overrides` に流し込むため対話プロンプトは出ず、`samconfig.toml` も不要。
`--resolve-s3` によりアーティファクト用 S3 バケットも無ければ自動作成される。
CloudFormation スタック（既定 `apex-notif`、`STACK_NAME` で変更可）が存在しなければ全リソースを
新規作成し、以降は差分だけ更新する。生の `sam` サブコマンドが要る場合は `run --rm sam <...>` を使う。

AWS 認証情報は `.env` から読む（`docker-compose.deploy.yml` の `env_file`）。`.env.example` を
コピーして `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` / `AWS_REGION`（一時認証情報なら
`AWS_SESSION_TOKEN` も）を設定する。`~/.aws` のマウントや `AWS_PROFILE` は不要。

## コスト見積り（AWS 無料枠内）

| サービス | 見積り | 無料枠 |
|----------|--------|--------|
| Lambda 呼び出し | Poller ≈ 8,640/月(5分間隔) + Web 少量 | 100 万/月 |
| Lambda 実行時間 | 256MB × 短時間 | 40 万 GB-秒/月 |
| DynamoDB (プロビジョンド) | 25 RCU/25 WCU（2表で 5+20/5+20） | 25GB + 25 RCU/25 WCU（永久） |
| EventBridge Scheduler | ≈ 8,640/月 | 1,400 万/月 |
| Function URL | 追加課金なし | — |
| CloudWatch Logs | 保持 14 日で上限 | 取込 5GB + 保存 5GB/月 |
| S3 (SAM アーティファクト) | 数 MB | 5GB(12ヶ月) |

→ 実質 **$0/月**（無料枠内）。DynamoDB は**プロビジョンドモード**を採用している点が要。
オンデマンド（PAY_PER_REQUEST）だと R/W の無料枠が一切効かず、毎分の Scan が
月 $1〜2 程度の従量課金になるため、永久無料枠（プロビジョンド 25 RCU/25 WCU）に収まる
配分（Users 5/5 + Friends 20/20 = 25/25）に固定している。ログは無期限保持だと保存料が
積み上がるため、LogGroup を保持 14 日で明示作成して上限を抑えている。枠を超えても従量課金はごく僅少。

## テスト

- DynamoDB は [`moto`](https://docs.getmoto.org/) の `mock_aws` で**インプロセスにモック**するため、
  DynamoDB Local コンテナは不要（[app/tests/conftest.py](../app/tests/conftest.py) が両テーブルを作成）。
- Steam / Discord は従来どおりモック HTTP サーバ（[mocks/](../mocks/)）に対して結合テストする。
- 実行: `docker compose -f docker-compose.test.yml up --build --abort-on-container-exit --exit-code-from tests`
- 検証項目は不変: 起動時ちょうど 1 回通知 / プレイ中は再通知なし / 再起動で再通知 /
  非対象ゲーム無視 / 共有フレンドは 1 回だけ取得し両者に通知 / OFF は無視。

## 制約・注意

- **既定のポーリング間隔は 5 分**（`PollSchedule` で変更可、最小粒度は EventBridge Scheduler の 1 分）。
  旧構成の秒単位設定より粗く、Apex 起動の通知は最大で間隔ぶん遅延する。また起動〜終了が
  間隔内（既定 5 分）に収まる短いセッションは検出漏れになりうる。リアルタイム性を上げたい場合は
  `rate(1 minute)` まで縮められるが、DynamoDB の Scan 頻度と Steam API コール数が増える。
- Function URL のドメインは**関数を再作成すると変わる**。安定させたい場合は前段に CloudFront +
  独自ドメインを置き `PUBLIC_BASE_URL` を設定する。
- 監視できるのは Steam プロフィール/ゲーム情報が「公開」のフレンドのみ（Steam の仕様、旧構成と同じ）。
