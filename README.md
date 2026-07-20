# 🎮 Apex フレンド通知 (Apex Friend Notifier)

Steam のフレンドが **Apex Legends** を起動したら、あなたの **Discord** に通知するツールです。

- **セットアップは「Steam でログイン」ボタンだけ** — Steam ID の手入力は不要（Steam OpenID 認証）
- **中央ホスト型 Web サービス** — 運営者がサーバを1つ立てれば、多くの人がそのまま使える
- **通知先は Discord Webhook** — 専用アプリのインストール不要、iOS / Android どちらもスマホにプッシュ

## 仕組み

Steam には「フレンドがゲームを起動した」というプッシュ通知の API はありません。そのため本ツールは
Steam Web API を **定期ポーリング**し、各フレンドの現在プレイ中ゲームを監視します。
`Apex以外 → Apex` への遷移（＝起動）を検出したときだけ、一度だけ Discord に通知します。

本ツールは **AWS Lambda によるサーバレス構成**で動きます（常時稼働サーバは不要）。

```mermaid
flowchart TB
    Browser["🌐 ブラウザ<br/>(利用者)"]
    Steam["Steam Web API / OpenID"]
    Discord["Discord Webhook"]
    Phone["📱 スマホ通知"]

    subgraph AWS["AWS (サーバレス構成)"]
        WebLambda["Web Lambda<br/>FastAPI + Mangum<br/>(Function URL)"]
        Scheduler["EventBridge Scheduler<br/>(定期起動 / 既定5分・最短1分)"]
        PollerLambda["Poller Lambda<br/>poll_once()<br/>Apex以外→Apex を検出"]
        DynamoDB[("DynamoDB<br/>ユーザー・監視フレンド状態")]
    end

    Browser -->|"① Steam でログイン (OpenID)"| WebLambda
    WebLambda <-->|"認証・フレンド取得"| Steam
    WebLambda -->|"② ユーザー/Webhook/フレンド設定を保存"| DynamoDB

    Scheduler -->|"③ 定期起動"| PollerLambda
    PollerLambda -->|"④ enabled フレンドを読取・状態更新"| DynamoDB
    PollerLambda <-->|"⑤ 現在プレイ中ゲームをポーリング"| Steam
    PollerLambda -->|"⑥ Apex起動を検出したら一度だけ通知"| Discord
    Discord --> Phone
```

- **Web Lambda**: FastAPI を Mangum でラップし、Lambda Function URL で公開（ログイン・ダッシュボード）。
- **Poller Lambda**: `poll_once()` を EventBridge Scheduler が定期起動し、Steam をポーリング。
- **DynamoDB**: ユーザー・監視フレンドの状態を保持（サーバレスで従量課金）。

詳細な設計は [docs/aws-lambda-design.md](docs/aws-lambda-design.md) を参照。

### 制約（重要）
- 監視できるのは **プロフィールとゲーム情報が「公開」のフレンドのみ**（Steam の仕様）。
- 通知は既定 **5 分ごと**（`POLL_SCHEDULE` で変更可、最短 1 分まで）。リアルタイムではなく、
  間隔内に収まる短いプレイは検出されないことがあります。

## 使い方（利用者）
1. 運営者から共有された URL を開く
2. **「Steam でログイン」** をクリック
3. Discord チャンネルの「連携サービス → ウェブフック」で作った **Webhook URL** を貼り付けて保存
4. 「フレンド一覧を取得/更新」を押し、通知したいフレンドを ON にする

## 本番セットアップ（運営者）— AWS Lambda

構成: **Web Lambda**（FastAPI + Mangum / Function URL）＋ **Poller Lambda**（EventBridge Scheduler で
定期起動）＋ **DynamoDB**。IaC は **AWS SAM**（[template.yaml](template.yaml)）。常時稼働サーバ・
証明書運用・独自ドメインは不要です。設計の詳細は [docs/aws-lambda-design.md](docs/aws-lambda-design.md)。

### 前提
- Docker（`sam` はローカルに入れず、Docker 経由で実行します）
- AWS アカウントと認証情報（IAM ユーザーのアクセスキー。`~/.aws` は不要で、`.env` で管理します）

### 手順

1. **Steam Web API キーを取得**: <https://steamcommunity.com/dev/apikey>
   - Steam アカウントが必要（少額の購入済み or 電話認証が求められる場合あり）。
   - 「ドメイン名」欄は後述の Function URL を後から登録できます（初回は任意の値で可）。
2. **セッションシークレットを生成**: `openssl rand -hex 32`
3. **`.env` を設定**: `cp .env.example .env` して以下を記入（`.env` は Git 管理外）。
   デプロイに必要な値はすべてここから読み込まれ、対話プロンプトは出ません。
   - AWS 認証情報: `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` / `AWS_REGION`
     （`~/.aws` や `AWS_PROFILE` は不要）
   - アプリ設定: `STEAM_API_KEY`（手順1）/ `SESSION_SECRET`（手順2）
   - 任意: `STACK_NAME`（既定 `apex-notif`）/ `POLL_SCHEDULE`（既定 `rate(5 minutes)`）
4. **SAM コンテナイメージをビルド**（初回のみ）:

   ```bash
   docker compose -f docker-compose.deploy.yml build
   ```

5. **デプロイ**（ビルド＆デプロイを非対話でまとめて実行）:

   ```bash
   docker compose -f docker-compose.deploy.yml run --rm deploy
   ```

   このコマンドは CloudFormation スタック（既定 `apex-notif`）を作成/更新します。
   **Lambda×2 / DynamoDB テーブル×2 / EventBridge Scheduler / Function URL / IAM /
   CloudWatch ロググループ**のうち存在しないものは初回に自動作成し、2 回目以降は差分だけ更新します
   （手入力・`samconfig.toml`・S3 バケットの手動用意は不要）。
   完了後、出力 `WebFunctionUrl`（`https://<id>.lambda-url.<region>.on.aws/`）が公開 URL です。

   > 生の `sam` サブコマンドを使いたい場合は `run --rm sam <...>`（例
   > `run --rm sam deploy --guided`）を利用できます。
6. **Steam に URL を登録**: Steam API キーの「ドメイン名」欄に上記 Function URL のホストを設定。
7. **動作検証**:

   ```bash
   curl -fsS <WebFunctionUrl>healthz   # {"status":"ok"} が返る
   ```

   ブラウザで `WebFunctionUrl` を開き、「Steam でログイン」→ Steam 認証 → ダッシュボードに戻ることを確認。
   Poller を即時実行して確認したい場合:

   ```bash
   docker compose -f docker-compose.deploy.yml run --rm sam remote invoke PollerFunction
   ```

> `PUBLIC_BASE_URL` は空のままで構いません（受信リクエストの Host = Function URL から自動導出します）。
> 前段に CloudFront + 独自ドメインを置く場合のみ設定してください。

### 費用（AWS 無料枠内でほぼ $0）

Lambda 呼び出し（Poller 5 分間隔 ≒ 8,640/月）・実行時間・DynamoDB（プロビジョンド
25 RCU/25 WCU、永久無料枠内）・EventBridge Scheduler はいずれも無料枠に十分収まります。
Function URL に追加課金はありません。
詳細な内訳は [docs/aws-lambda-design.md](docs/aws-lambda-design.md#コスト見積りaws-無料枠内)。

### 運用
- **状態のバックアップ**: DynamoDB の **ポイントインタイムリカバリ（PITR）** を有効化するか、
  `aws dynamodb export-table-to-point-in-time` で S3 にエクスポートします。
- **アップグレード / ロールバック**: `sam build && sam deploy`（Docker 経由）で再デプロイ。
  CloudFormation スタックとして管理されるため、失敗時は自動ロールバックされます。
- **ログ**: CloudWatch Logs（`/aws/lambda/<stack>-web` / `/aws/lambda/<stack>-poller`、
  保持 14 日）。`sam logs -n PollerFunction --stack-name <stack> --tail` でも参照できます。
- **ポーリング間隔の変更**: `.env` の `POLL_SCHEDULE`（例 `rate(2 minutes)`）を変えて再デプロイ。

### 規模とレート制限
Steam Web API は公称 **10万コール/日 / キー**。本ツールはフレンドをユーザー横断で集約して取得
（[app/app/poller.py](app/app/poller.py)）するため、コール数は「ユーザー数」ではなく
**ユニーク監視フレンド数 ÷ 100** に比例します。1サイクル = `ceil(ユニークフレンド数 / 100)` コール、
1日あたり `× (86400 / ポーリング間隔秒)`。既定の 5 分間隔なら、ユニークフレンド 100 人以下で
1日約 288 コールに収まり、上限に対し十分な余裕があります（1 分間隔でも約 1,440 コール）。ポーラー側の DynamoDB アクセスは
enabled フレンドの Scan です（数百規模で安価。将来は GSI 追加で Query 化可能）。

## テスト（docker-compose + モック）
実際の Steam / Discord に接続せず、**モック Steam API** と **モック Discord 受信サーバ**を立てて
ポーリング〜通知の統合テストを実行します。

```bash
docker compose -f docker-compose.test.yml up --build \
    --abort-on-container-exit --exit-code-from tests
```

検証内容（[app/tests/test_poller.py](app/tests/test_poller.py)）:

- Apex 起動の瞬間に **ちょうど1回** 通知する
- Apex プレイ中の間は **再通知しない**
- 一度終了して再起動したら **再び通知する**
- Apex 以外のゲームでは通知しない
- OFF にしたフレンドは無視する

DynamoDB は `moto` でインプロセスにモックするため、DB コンテナは不要です。

## ローカル開発

Web を手元で動かす場合は uvicorn + DynamoDB Local を使います:

```bash
# DynamoDB Local を起動（別ターミナル）
docker run --rm -p 8000:8000 amazon/dynamodb-local
# 依存インストール & 起動
cd app && pip install -r requirements-dev.txt
DYNAMODB_ENDPOINT_URL=http://localhost:8000 DEV_LOGIN=true uvicorn app.main:app --reload
```

`.env` で `DEV_LOGIN=true` にすると `POST /auth/dev-login`（フォーム `steam_id`）で
OpenID を通さずログインでき、開発時に便利です（**本番では必ず false**）。
テーブルは初回に手動作成が必要です（`aws dynamodb create-table ...` または
[app/tests/conftest.py](app/tests/conftest.py) のスキーマ定義を参照）。

## 構成
```
template.yaml           SAM: Lambda×2 / Function URL / EventBridge / DynamoDB / IAM
docker-compose.deploy.yml + deploy/  SAM CLI を Docker で実行(ローカルに sam 不要)
app/                    アプリ本体
  app/main.py           FastAPI ルート・セッション・フレンド同期
  app/poller.py         ポーリング＋エッジ検出（コアロジック / poll_once）
  app/repo.py           DynamoDB データアクセス層（dataclass で公開）
  app/config.py         環境変数ベースの設定
  app/steam.py          Steam Web API クライアント（ベースURL差し替え可能）
  app/steam_openid.py   Steam OpenID ログイン
  app/discord.py        Discord Webhook 送信
  app/handlers/web.py     Lambda エントリ（Mangum(app)）
  app/handlers/poller.py  Lambda エントリ（EventBridge → poll_once）
  tests/                pytest（moto + モックに対する統合テスト）
mocks/steam/            モック Steam Web API（/__set で状態操作）
mocks/discord/          モック Discord 受信サーバ（/__received で検証）
docs/aws-lambda-design.md   アーキテクチャ設計ドキュメント
legacy/                 旧 VM 構成（Caddy/compose/oracle-setup、参考用）
```

## 監視ゲームの変更 / 拡張
現在は Apex 固定（`TARGET_APP_ID`）。`TARGET_APP_ID` / `TARGET_GAME_NAME`（SAM Parameter）を
変えれば別ゲームにできます。ユーザーごとの任意ゲーム対応は `MonitoredFriend` に
対象 AppID を持たせる拡張で対応可能な設計です。
