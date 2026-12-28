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

# signed <true|false> <what> <signatures file> <comments>
cat >"$dir/gh" <<'EOF'
#!/bin/sh
for a in "$@"; do case $a in signatures) cat "$FAKE.s" ;; comments*) cat "$FAKE.c" ;; esac; done
EOF
signed() {
  printf "%s\n" "$3" >"$FAKE.s"; printf "%s\n" "$4" >"$FAKE.c"
  if SIGNATURES=signatures COMMENTS=comments OPENER_ID=$other SIGN_COMMENT='I agree.' \
    "$(dirname "$script")/cla-opener.sh" >/dev/null 2>&1; then got=true; else got=false; fi
  if [ "$got" = "$1" ]; then echo "ok   $2"; else echo "FAIL $2: expected $1, got $got"; bad=1; fi
}
none='{"signedContributors":[]}'
signed true 'opener in the signatures file' '{"signedContributors":[{"id":555}]}' '[]'
signed true 'opener signs with a comment' "$none" '[{"user":{"id":555},"body":" i agree.\r\n"}]'
signed false 'someone else signs' '{"signedContributors":[{"id":556}]}' '[{"user":{"id":556},"body":"I agree."}]'
signed false 'opener says something else' "$none" '[{"user":{"id":555},"body":"I agree. Not!"}]'
signed false 'nobody signed' "$none" '[]'
signed false 'the API fails' '{"message":"Not Found"}' '{"message":"Not Found"}'
exit "$bad"
