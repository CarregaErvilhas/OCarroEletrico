#!/bin/sh
# Fails unless the account that opened the pull request signed the CLA: in the signatures file, or
# with the exact signing comment on this pull request. The comment is then added to the file, with
# the same fields the CLA action writes, so nobody signs twice.
# Env: GH_TOKEN, REPO, REPO_ID, PR_NUMBER, OPENER_ID, SIGNATURES_PATH, SIGNATURES_BRANCH,
# SIGN_COMMENT. RETRY_DELAY is for the tests.
# Called by cla.yml. Tests: scripts/test-own-pr.sh
set -eu
contents="repos/$REPO/contents/$SIGNATURES_PATH"

# The signatures file as the API gives it: its sha and its content in base64.
fetch() { file=$(gh api "$contents?ref=$SIGNATURES_BRANCH") || file='{}'; }
signatures() { printf '%s' "$file" | jq '.content | gsub("\\s"; "") | @base64d | fromjson'; }
recorded() { signatures | jq -e --argjson id "$OPENER_ID" 'any(.signedContributors[]; .id == $id)'; }

fetch
if recorded >/dev/null 2>&1; then echo 'signed before'; exit 0; fi

entry=$(gh api --paginate "repos/$REPO/issues/$PR_NUMBER/comments?per_page=100" |
  jq -ces --argjson id "$OPENER_ID" --arg text "$SIGN_COMMENT" \
    --argjson repo "$REPO_ID" --argjson pr "$PR_NUMBER" '
    def norm: gsub("^\\s+|\\s+$"; "") | ascii_downcase;
    add // [] | map(select(.user.id == $id and (.body | norm) == ($text | norm))) | first // empty
    | {name: .user.login, id: .user.id, comment_id: .id, created_at, repoId: $repo, pullRequestNo: $pr}') || {
  echo '::error::Whoever opens the pull request has to sign the CLA too, with that same account.'
  echo "Comment on the pull request with exactly: $SIGN_COMMENT"
  exit 1
}

# The sha makes GitHub refuse the write if someone else signed in between: read again and retry.
for try in 1 2 3; do
  if new=$(signatures 2>/dev/null | jq --indent 3 --argjson e "$entry" '.signedContributors += [$e]') &&
    [ -n "$new" ] &&
    gh api -X PUT "$contents" -f branch="$SIGNATURES_BRANCH" \
      -f sha="$(printf '%s' "$file" | jq -r .sha)" \
      -f message="Record a CLA signature from #$PR_NUMBER" \
      -f content="$(printf '%s' "$new" | base64 | tr -d '\n')" >/dev/null; then
    echo 'signed on this pull request, now recorded'; exit 0
  fi
  [ "$try" = 3 ] || sleep "${RETRY_DELAY:-3}"
  fetch
  if recorded >/dev/null 2>&1; then echo 'signed before'; exit 0; fi
done
echo "::warning::Signed on this pull request, but the signature wasn't recorded: run this check again."
