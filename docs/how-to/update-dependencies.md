# Update the dependencies

A scheduled Claude task does this every week and follows this page. By hand it is the same.

## The rules

- **At least 3 days old.** `exclude-newer` in `pyproject.toml` makes uv refuse anything younger. Keep to it for
  GitHub Actions too. The one exception is a version that fixes a known vulnerability in what is locked now.
- **An update that cannot break** is merged when every check is green.
- **An update that can break is never merged without the owner.** That is the first number that is not zero going up:
  1.x to 2.x, but also 0.32 to 0.33. It gets a plan and a branch, see below.
- **`llama-cpp-python` and `laya` stay where they are.** The measured routing depends on them, so they count as
  breaking whatever the number says. See [Measure and improve the router](measure-the-router.md).
- Never weaken a test or a check to get an update through.

## Update what cannot break

```sh
python scripts/update_deps.py --check   # Python 3.11 or newer: what would change, and what is breaking
python scripts/update_deps.py           # writes uv.lock
```

Commit that on a branch `deps/<date>` and open a pull request. The workflow `dependencies` then

- installs `uv.lock` on Linux and on a Mac, and runs the tests with the real packages;
- installs and imports the extras `torch` and `laya`;
- routes 40 stored prompts with the real Qwen on `llamacpp`, and fails when more than 5% go to another target
  than when they were measured.

Not covered: routing on `mlx` and `torch`, and answers of the local model. The runners have too little memory for
the default model.

When it is red, leave the package that causes it out (`uv lock -P 'name==<old version>'`) and say so.

## A breaking update

One package, or a set that belongs together such as `mlx` and `mlx-metal`, per branch:

```sh
git switch -c deps/major-<package>-<version> origin/main
python scripts/update_deps.py --major <package>
```

Open it as a **draft** pull request that starts with `Do not merge: needs a decision`. Let the checks run, repair
what falls over on that branch, and write the plan in the description:

1. **What changes:** from, to, and the breaking changes in the release notes that touch code here. Name file and line.
2. **What fell over:** each failed check with its cause, and the commit that repairs it.
3. **What a user notices:** Python or macOS versions dropped, speed, memory, downloads.
4. **What the checks do not cover,** and the command to try it by hand on a Mac.
5. **Advice:** do it now, wait for something, or skip; with the effort, and how to go back.

A later run updates the same branch and plan instead of opening another. For `llama-cpp-python`, `laya` and
anything that shifts the routing, measuring again on all labelled prompts is part of the plan.
