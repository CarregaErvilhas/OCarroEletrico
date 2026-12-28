#!/bin/sh
# Prints `own=true` when a pull request is the maintainer's own, `own=false` otherwise:
#   1. the maintainer or Dependabot opened it;
#   2. its branch is in the repo itself, not in a fork;
#   3. every push to the branch, since it was created, was by one of them.
# It only believes the accounts GitHub authenticated, by numeric id. A commit's author is free text.
# When GitHub can't tell who pushed, the answer is false.
# Env: GH_TOKEN, REPO, HEAD_REPO, HEAD_REF, HEAD_SHA, OPENER_ID; or, for an event without the pull
# request's data, only GH_TOKEN, REPO and PR_NUMBER. RETRY_DELAY is for the tests.
# Called by dco-check.yml and cla.yml. Tests: scripts/test-own-pr.sh
set -eu
trusted='[168366, 49699333]'  # FernandoMiguel, dependabot[bot]

no() { echo "not the maintainer's own pull request: $1" >&2; echo own=false; exit 0; }

if [ -z "${HEAD_SHA:-}" ] && [ -n "${PR_NUMBER:-}" ]; then
  pr=$(gh api "repos/$REPO/pulls/$PR_NUMBER") || no 'GitHub did not give the pull request'
  field() { printf '%s' "$pr" | jq -r "$1 // empty"; }
  HEAD_REPO=$(field .head.repo.full_name)
  HEAD_REF=$(field .head.ref)
  HEAD_SHA=$(field .head.sha)
  OPENER_ID=$(field .user.id)
fi
[ -n "$HEAD_SHA" ] && [ -n "$HEAD_REF" ] || no 'no head branch'
[ "$HEAD_REPO" = "$REPO" ] || no 'the branch is in a fork'
printf '%s' "$OPENER_ID" | jq -e --argjson t "$trusted" '. as $id | $t | index($id) != null' >/dev/null ||
  no 'someone else opened it'

# The branch's pushes, newest first, from the head being checked back to the branch's creation.
# A push can take a few seconds to show up.
for try in 1 2 3 4; do
  pushers=$(gh api --paginate -X GET "repos/$REPO/activity" -f ref="refs/heads/$HEAD_REF" -f per_page=100 |
    jq -cs --arg head "$HEAD_SHA" 'add // []
      | (map(.after == $head) | index(true)) as $from
      | if $from == null then null else .[$from:] end
      | if . == null then null else
          (map(.activity_type == "branch_creation") | index(true)) as $to
          | if $to == null then ["unknown"] else .[:$to + 1] | map(.actor.id) | unique end
        end') || pushers=null
  [ "$pushers" = null ] || break
  [ "$try" = 4 ] || sleep "${RETRY_DELAY:-5}"
done
[ "$pushers" != null ] || no 'GitHub has no record of the last push'
printf '%s' "$pushers" | jq -e --argjson t "$trusted" 'length > 0 and (. - $t == [])' >/dev/null ||
  no 'someone else pushed to the branch'
echo own=true
