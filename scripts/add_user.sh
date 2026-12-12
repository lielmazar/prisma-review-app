#!/usr/bin/env bash
# Invite a person to the app and put them in groups.
#   scripts/add_user.sh someone@example.org reviewers            # a screener
#   scripts/add_user.sh you@example.org reviewers admins         # screener who also reconciles
#   scripts/add_user.sh you+rater-a@example.org ai-raters         # an AI rater account (MCP only; one per model)
# Cognito emails them a temporary password; they set their own at first sign-in.
set -euo pipefail
EMAIL="$1"; shift
STACK="${STACK:-PrismaReviewApp}"
export AWS_REGION="${AWS_REGION:-us-east-1}"
POOL=$(aws cloudformation describe-stacks --stack-name "$STACK" \
  --query "Stacks[0].Outputs[?OutputKey=='UserPoolId'].OutputValue" --output text)
aws cognito-idp admin-create-user --user-pool-id "$POOL" --username "$EMAIL" \
  --user-attributes Name=email,Value="$EMAIL" Name=email_verified,Value=true \
  --desired-delivery-mediums EMAIL >/dev/null
for G in "$@"; do
  aws cognito-idp admin-add-user-to-group --user-pool-id "$POOL" --username "$EMAIL" --group-name "$G"
done
echo "invited $EMAIL to groups: $*"
