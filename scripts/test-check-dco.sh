#!/bin/sh
# Tests scripts/check-dco.sh on a throwaway repo. Usage: scripts/test-check-dco.sh
set -eu
script=$(cd "$(dirname "$0")" && pwd)/check-dco.sh
dir=$(mktemp -d)
trap 'rm -rf "$dir"' EXIT
cd "$dir"
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_SYSTEM=/dev/null
export GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@example.com
git init -q
git commit -q --allow-empty --author 'Base <base@example.com>' -m base
base=$(git rev-parse HEAD)
exempt='owner@example.com bot[bot]@example.com'
bad=0

# expect <pass|fail> <exempt emails> <what> <author> [<sign-off>]: one commit on top of base.
expect() {
  git reset -q --hard "$base"
  git commit -q --allow-empty --author "$4" -m "x${5:+

Signed-off-by: $5}"
  verdict "$1" "$2" "$3"
}
verdict() {
  if DCO_EXEMPT_EMAILS=$2 "$script" "$base..HEAD" >/dev/null; then got=pass; else got=fail; fi
  if [ "$got" = "$1" ]; then echo "ok   $3"; else echo "FAIL $3: expected $1, got $got"; bad=1; fi
}

expect pass '' 'signed off' 'Ana <ana@example.com>' 'Ana <ana@example.com>'
expect fail '' 'not signed off' 'Ana <ana@example.com>'
expect fail '' 'signed off with another email' 'Ana <ana@example.com>' 'Ana <other@example.com>'
expect fail '' "exempt author in someone else's pull request" 'Owner <owner@example.com>'
expect pass "$exempt" 'exempt author' 'Owner <Owner@Example.com>'
expect pass "$exempt" 'exempt bot, brackets in the email' 'bot[bot] <bot[bot]@example.com>'
expect fail "$exempt" 'brackets are not a pattern' 'x <botb@example.com>'
expect fail "$exempt" 'part of an exempt email' 'x <wner@example.com>'
expect fail "$exempt" 'exempt email as the name' 'owner@example.com <x@example.com>'
expect fail "$exempt" 'empty email' 'Ana <>'
expect fail "$exempt" 'someone else, not signed off' 'Ana <ana@example.com>'
git commit -q --allow-empty --author 'Owner <owner@example.com>' -m on-top
verdict fail "$exempt" "someone else's commit under an exempt one"
exit "$bad"
