#!/bin/sh
# Fails unless the account that opened the pull request signed the CLA: in the signatures file, or
# with the exact signing comment on this pull request.
# Env: GH_TOKEN, OPENER_ID, SIGNATURES and COMMENTS (API paths), SIGN_COMMENT.
# Called by cla.yml. Tests: scripts/test-own-pr.sh
set -eu
if gh api -H 'Accept: application/vnd.github.raw+json' "$SIGNATURES" |
  jq -e --argjson id "$OPENER_ID" 'any(.signedContributors[]; .id == $id)' >/dev/null; then
  echo 'signed before'; exit 0
fi
if gh api --paginate "$COMMENTS?per_page=100" | jq -es --argjson id "$OPENER_ID" --arg text "$SIGN_COMMENT" '
  def norm: gsub("^\\s+|\\s+$"; "") | ascii_downcase;
  add // [] | any(.[]; .user.id == $id and (.body | norm) == ($text | norm))' >/dev/null; then
  echo 'signed on this pull request'; exit 0
fi
echo '::error::Whoever opens the pull request has to sign the CLA too, with that same account.'
echo "Comment on the pull request with exactly: $SIGN_COMMENT"
exit 1
