#!/usr/bin/env sh
# 非対話・ワンコマンドのデプロイ。存在しないリソース（Lambda×2 / DynamoDB×2 /
# EventBridge Scheduler / Function URL / IAM / CloudWatch LogGroup）は
# CloudFormation が初回に作成し、以降は差分のみ更新する。パラメータは .env から流し込む
# ため手入力は不要。docker-compose.deploy.yml の `deploy` サービスから実行される。
#
#   docker compose -f docker-compose.deploy.yml run --rm deploy
#
set -eu

STACK_NAME="${STACK_NAME:-apex-notif}"

# 必須シークレットが未設定なら早期に失敗させる（対話プロンプトは出ない）。
: "${STEAM_API_KEY:?STEAM_API_KEY is required (.env に設定してください)}"
: "${SESSION_SECRET:?SESSION_SECRET is required (.env に設定してください)}"

echo ">> sam build"
sam build

echo ">> sam deploy (stack: ${STACK_NAME}, region: ${AWS_REGION:-ap-northeast-1})"

# パラメータは位置パラメータで組み立てる。各要素を1引数として保持するのに加え、
# 値にスペースを含むもの（PollSchedule="rate(1 minute)" / TargetGameName="Apex Legends"）は
# リテラルのダブルクオートで囲む。SAM CLI の --parameter-overrides パーサは
# 渡された文字列を空白で再分割するため、シェルの引数境界だけでは
# "rate(1" / "Apex" のように途中で切れてしまう。埋め込んだ "…" を1トークンとして
# 認識させることで防ぐ（囲みクオートは SAM 側で除去される）。
set -- \
  "SteamApiKey=${STEAM_API_KEY}" \
  "SessionSecret=${SESSION_SECRET}" \
  "PollSchedule=\"${POLL_SCHEDULE:-rate(5 minutes)}\"" \
  "TargetAppId=${TARGET_APP_ID:-1172470}" \
  "TargetGameName=\"${TARGET_GAME_NAME:-Apex Legends}\""

# PublicBaseUrl は任意。空だと sam が "Key=" を不正フォーマットとして拒否するため、
# 非空のときだけ渡す。空の場合は template の Default:"" が使われ、
# リクエストの Host（Function URL）から導出される。
if [ -n "${PUBLIC_BASE_URL:-}" ]; then
  set -- "$@" "PublicBaseUrl=${PUBLIC_BASE_URL}"
fi

sam deploy \
  --stack-name "$STACK_NAME" \
  --resolve-s3 \
  --no-confirm-changeset \
  --no-fail-on-empty-changeset \
  --capabilities CAPABILITY_IAM \
  --region "${AWS_REGION:-ap-northeast-1}" \
  --parameter-overrides "$@"
