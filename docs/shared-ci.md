# Shared CI workflows

This repo hosts the group's shared CI. Each rule has one copy here; the other repos call it.

| Workflow | What it does | Used here |
| --- | --- | --- |
| `.github/workflows/indexnow.yml` | Submits a site's sitemap to IndexNow after a deploy | `pages.yml` |
| `.github/workflows/dco-check.yml` | Fails a pull request with a commit lacking a matching `Signed-off-by` | `dco.yml` |
| `.github/workflows/cla.yml` | CLA signature check with CLA Assistant Lite | no (this repo uses the DCO) |

Callers in other repos pin a full commit SHA, like any action:

```yaml
uses: CarregaErvilhas/OCarroEletrico/.github/workflows/<file>@<sha> # main
```

A change here reaches a caller only when its pin moves.

A called job reports its check as `<caller job id> / <called job id>`. Renaming a job id breaks any ruleset that requires the check, and moving a repo from its own job to a caller changes the name too: update the ruleset in the same step.

## IndexNow

| Input | Required | Meaning |
| --- | --- | --- |
| `host` | yes | Host without scheme. `https://<host>/sitemap.xml` lists the URLs |
| `key` | yes | IndexNow key, published at `https://<host>/<key>.txt`. Not a secret |

The job never fails the run. The caller chooses when it runs:

```yaml
  indexnow:
    needs: deploy
    if: github.event_name == 'push'
    uses: CarregaErvilhas/OCarroEletrico/.github/workflows/indexnow.yml@<sha> # main
    with:
      host: <host>
      key: <key>
```

## DCO

No inputs. The caller is the whole `.github/workflows/dco.yml`:

```yaml
name: DCO
on: pull_request
permissions:
  contents: read
jobs:
  dco:
    uses: CarregaErvilhas/OCarroEletrico/.github/workflows/dco-check.yml@<sha> # main
```

The check name is `dco / dco`.

The script comes from this repo, never from the caller's checkout, so a pull request can't edit the rule that checks it. The workflow reads its own source from `job.workflow_repository` and `job.workflow_sha`, so the script is the one at the pinned SHA. `github.workflow_sha` would not do: in a called workflow, the `github` context belongs to the caller. The run fails if either value is empty, and the log prints the source used.

This repo calls the workflow by local path, which resolves to the pull request's own merge commit. For that case only, the script is taken from the pull request's base commit.

In the maintainer's own pull requests, commits by the maintainer, Claude and Dependabot pass without a matching sign-off. Anyone else's commit still needs one. A pull request is the maintainer's own when all three hold:

1. the maintainer or Dependabot opened it;
2. its branch is in the repo itself, not in a fork;
3. every push to the branch, since it was created, was by one of them.

`scripts/own-pr.sh` decides, from the accounts GitHub authenticated (the third condition reads the repo's activity log). When GitHub can't tell who pushed, the pull request gets no exemption. A commit's author is free text that anyone can forge, so on its own it exempts nobody. `scripts/test-own-pr.sh` and `scripts/test-check-dco.sh` test the scripts.

A `pull_request` run still reads the caller's workflow files from the pull request, so changes under `.github/` need review.

A caller's local `scripts/check-dco.sh`, if kept for use before pushing, is not what CI runs.

## CLA

| Input | Required | Default | Meaning |
| --- | --- | --- | --- |
| `document-url` | yes | | URL of the CLA |
| `sign-comment` | yes | | Exact comment that signs it, as written in the CLA |
| `notsigned-comment` | yes | | Posted when an author hasn't signed |
| `allsigned-comment` | yes | | Posted when every author has signed |
| `allowlist` | yes | | Comma-separated logins that don't sign |
| `signatures-path` | no | `signatures/v1/cla.json` | Bump the version when the terms change |
| `branch` | no | `cla-signatures` | Branch of the caller's repo that holds the signatures |

The only token is the caller's `GITHUB_TOKEN`, which the called workflow receives by itself: pass no secrets. The caller must declare both triggers, grant the permissions (a called workflow can't raise them), and keep `name: CLA`, which the action uses to rerun the check after a signing comment.

```yaml
name: CLA
on:
  issue_comment:
    types: [created]
  pull_request_target:
    types: [opened, synchronize, reopened, closed]
permissions:
  actions: write
  contents: write
  pull-requests: write
  statuses: write
jobs:
  cla:
    uses: CarregaErvilhas/OCarroEletrico/.github/workflows/cla.yml@<sha> # main
    with:
      document-url: https://github.com/CarregaErvilhas/<repo>/blob/main/CLA.md
      sign-comment: <sentence from CLA.md>
      notsigned-comment: <text>
      allsigned-comment: <text>
      allowlist: <maintainer-login>,*[bot]
```

The CLA always runs. In the maintainer's own pull requests (same three conditions as the DCO), commits by `claude` need no signature; any other unsigned author still fails the check. Never put `claude` in `allowlist`: anyone can write that author in a commit.

The action only looks at the commits' authors. So that nobody passes with the email of someone in `allowlist`, the account that opens a pull request must have signed too, except the maintainer, Dependabot and the repo's own bots. The action only records people with commits in the pull request: an opener with none signs with the same comment, on each pull request they open.

Once the last author signs, the action reruns the failed check by itself. The exception is a maintainer's pull request that also has commits by `claude`: the run started by a comment doesn't exempt them, so rerun the check by hand after the signature.

`pull_request_target` runs with write permissions even for forks. Neither the caller nor `cla.yml` may check out or run the pull request's code. `cla.yml` checks out only this repo, at the SHA the caller pinned, for its scripts.
