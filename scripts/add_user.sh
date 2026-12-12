#!/usr/bin/env bash
# Add a person to the app as a researcher (or an AI rater account), in AWS CloudShell.
#   scripts/add_user.sh someone@example.org                     # a researcher: screens, reconciles, edits the protocol
#   scripts/add_user.sh you+rater-a@example.org ai-raters        # an AI rater account (MCP only; one per model)
# A new account gets an e-mail from Cognito with the app's address, the user name and a temporary password;
# they choose their own password at first sign-in. An existing account is only put in the group.
set -euo pipefail
EMAIL="$1"; shift
GROUP="${1:-researchers}"
STACK="${STACK:-PrismaReviewApp}"
export AWS_REGION="${AWS_REGION:-us-east-1}"
POOL=$(aws cloudformation describe-stacks --stack-name "$STACK" \
  --query "Stacks[0].Outputs[?OutputKey=='UserPoolId'].OutputValue" --output text)
if aws cognito-idp admin-get-user --user-pool-id "$POOL" --username "$EMAIL" >/dev/null 2>&1; then
  echo "$EMAIL already has an account"
else
  aws cognito-idp admin-create-user --user-pool-id "$POOL" --username "$EMAIL" \
    --user-attributes Name=email,Value="$EMAIL" Name=email_verified,Value=true \
    --desired-delivery-mediums EMAIL >/dev/null
  echo "invited $EMAIL (Cognito e-mails the temporary password)"
fi
aws cognito-idp admin-add-user-to-group --user-pool-id "$POOL" --username "$EMAIL" --group-name "$GROUP"
echo "$EMAIL is in $GROUP"
