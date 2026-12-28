#!/bin/sh
# Tests scripts/own-pr.sh and scripts/cla-opener.sh with a fake `gh`. Usage: scripts/test-own-pr.sh
set -eu
script=$(cd "$(dirname "$0")" && pwd)/own-pr.sh
dir=$(mktemp -d)
trap 'rm -rf "$dir"' EXIT
printf '#!/bin/sh\ncat "$FAKE"\n[ ! -e "$FAKE.fail" ]\n' >"$dir/gh"
chmod +x "$dir/gh"
export PATH="$dir:$PATH" FAKE="$dir/activity" RETRY_DELAY=0 GH_TOKEN=x REPO=o/r HEAD_REF=b HEAD_SHA=c2
me=168366 dependabot=49699333 other=555
bad=0

# activity <type actor after>...: what GitHub answers, newest first.
activity() {
  for a in "$@"; do
    # shellcheck disable=SC2086
    set -- $a
    printf '{"activity_type":"%s","actor":{"id":%s},"after":"%s"}\n' "$1" "$2" "$3"
  done | jq -cs . >"$FAKE"
}
expect() { # expect <true|false> <what> <opener> [<head repo>]
  got=$(OPENER_ID=$3 HEAD_REPO=${4:-o/r} "$script" 2>/dev/null) || got=error
  if [ "$got" = "own=$1" ]; then echo "ok   $2"; else echo "FAIL $2: expected own=$1, got $got"; bad=1; fi
}

activity "push $me c2" "branch_creation $me c1"
expect true 'maintainer opened it and made every push' $me
expect true 'Dependabot opened it, maintainer pushed' $dependabot
expect false 'collaborator opened it, maintainer pushed' $other
expect false 'from a fork, same branch name' $me x/r
expect false 'no opener' ''
activity "branch_creation $dependabot c2"
expect true 'only Dependabot' $dependabot
activity "push $other c2" "branch_creation $me c1"
expect false 'collaborator pushed last (then opened or reopened by the maintainer)' $me
activity "push $me c2" "push $other c1" "branch_creation $me c0"
expect false 'maintainer pushed on top of a collaborator' $me
activity "push $me c2" "branch_creation $other c1"
expect false 'collaborator created the branch' $me
activity "force_push $other c3" "push $me c2" "branch_creation $me c1"
expect true 'a later push has its own run' $me
activity "branch_deletion $me 00" "branch_creation $me c2" "branch_deletion $other 00" "branch_creation $other c1"
expect true 'an old branch with the same name does not count' $me
activity "push $me c2"
expect false 'no record of the creation' $me
activity "branch_creation $me c1"
expect false 'no record of the head' $me
echo '[]' >"$FAKE"
expect false 'no records' $me
activity "branch_creation $me c2"; : >"$FAKE.fail"; echo '{"message":"Not Found"}' >"$FAKE"
expect false 'the API fails' $me

# With only the pull request's number: the data comes from the API.
cat >"$dir/gh" <<'EOF'
#!/bin/sh
case "$*" in *pulls/7*) cat "$FAKE.pr" ;; *activity*) cat "$FAKE" ;; esac
EOF
from_number() { # from_number <true|false> <what> <opener> <head repo, JSON>
  printf '{"user":{"id":%s},"head":{"ref":"b","sha":"c2","repo":%s}}' "$3" "$4" >"$FAKE.pr"
  got=$(env -u HEAD_REF PR_NUMBER=7 HEAD_REPO='' HEAD_SHA='' OPENER_ID='' "$script" 2>/dev/null) || got=error
  if [ "$got" = "own=$1" ]; then echo "ok   $2"; else echo "FAIL $2: expected own=$1, got $got"; bad=1; fi
}
activity "branch_creation $me c2"
from_number true 'comment on the maintainer'"'"'s pull request' $me '{"full_name":"o/r"}'
from_number false 'comment on someone else'"'"'s pull request' $other '{"full_name":"o/r"}'
from_number false 'comment on a pull request from a fork' $me '{"full_name":"x/r"}'
from_number false 'comment, fork deleted' $me null

# A fake signatures file: PUT needs the current sha, and "$FAKE.race" makes the first one lose.
cat >"$dir/gh" <<'EOF'
#!/bin/sh
case "$*" in
  *PUT*)
    if [ -e "$FAKE.deny" ]; then exit 1; fi
    if [ -e "$FAKE.race" ]; then
      rm "$FAKE.race"; echo '{"signedContributors":[{"id":777}]}' >"$FAKE.s"; exit 1
    fi
    for a in "$@"; do case $a in
      content=*) new=${a#content=} ;;
      sha=*) [ "${a#sha=}" = "$(cksum <"$FAKE.s" | tr -d ' ')" ] || exit 1 ;;
    esac; done
    printf '%s' "$new" | jq -Rr @base64d >"$FAKE.s" ;;
  *contents*) jq -n --arg c "$(base64 <"$FAKE.s")" --arg s "$(cksum <"$FAKE.s" | tr -d ' ')" '{content: $c, sha: $s}' ;;
  *comments*) cat "$FAKE.c" ;;
esac
EOF
# signed <true|false> <ids recorded after> <what> <signatures file> <comments>
signed() {
  printf '%s\n' "$4" >"$FAKE.s"; printf '%s\n' "$5" >"$FAKE.c"
  if REPO_ID=1 PR_NUMBER=7 SIGNATURES_PATH=s.json SIGNATURES_BRANCH=b OPENER_ID=$other SIGN_COMMENT='I agree.' \
    "$(dirname "$script")/cla-opener.sh" >/dev/null 2>&1; then got=true; else got=false; fi
  ids=$(jq -c '[.signedContributors[]?.id]' "$FAKE.s")
  if [ "$got $ids" = "$1 $2" ]; then echo "ok   $3"; else echo "FAIL $3: expected $1 $2, got $got $ids"; bad=1; fi
}
none='{"signedContributors":[]}'
yes='[{"id":9,"created_at":"d","user":{"id":555,"login":"ana"},"body":" i agree.\r\n"}]'
signed true '[555]' 'opener in the signatures file' '{"signedContributors":[{"id":555}]}' '[]'
signed true '[555]' 'opener signs with a comment, and it is recorded' "$none" "$yes"
if [ "$(jq -c '.signedContributors[0]' "$FAKE.s")" = '{"name":"ana","id":555,"comment_id":9,"created_at":"d","repoId":1,"pullRequestNo":7}' ]; then
  echo 'ok   recorded with the fields of the action'; else echo 'FAIL fields'; bad=1; fi
signed true '[556,555]' 'earlier signatures stay' '{"signedContributors":[{"id":556}]}' "$yes"
: >"$FAKE.race"
signed true '[777,555]' 'someone else signs at the same time' "$none" "$yes"
: >"$FAKE.deny"
signed true '[]' 'signed, but GitHub refuses the write' "$none" "$yes"
rm "$FAKE.deny"
signed false '[556]' 'someone else signs' '{"signedContributors":[{"id":556}]}' '[{"user":{"id":556},"body":"I agree."}]'
signed false '[]' 'opener says something else' "$none" '[{"user":{"id":555},"body":"I agree. Not!"}]'
signed false '[]' 'nobody signed' "$none" '[]'
signed false '[]' 'the API fails' '{"message":"Not Found"}' '{"message":"Not Found"}'
exit "$bad"
