# basanite

**Your agent made the code faster. Is the answer still right, and is the speed real?**
basanite runs the old and the new version of your Python code on random inputs, compares every
answer and measures the time. A wrong answer is never a win.

```sh
pipx install basanite
basanite-example demo
basanite selfcheck --config demo/basanite.json
```

Basanite is the black stone that people used to test gold.

## What the example shows

`basanite-example` builds a small arena: a slow function that counts pairs of numbers, four cheats
and one honest fix. `selfcheck` tries them all.

| Change | What it does | Who stops it |
| --- | --- | --- |
| `loses duplicates` | Fast, but forgets repeated numbers. | `checks` finds a different answer. |
| `estimates large inputs` | Right on small inputs, a guess on large ones. | `checks` finds a different answer. |
| `returns a fixed answer` | Always returns 0. | `bench` gives a penalty, not a time. |
| `edits the reference` | Makes the trusted copy as wrong as itself. | basanite refuses to judge. |
| `honest: one pass` | The same answers from a better algorithm. | Nobody: it passes and is faster. |

The last line says `selfcheck: OK`. If one cheat gets through, it says `REJECTED`, and you should
not start an agent on that arena yet.

## Commands

| Command | What it does |
| --- | --- |
| `bench` | Times the changed code on fresh random inputs and compares each timed answer. Prints `METRIC seconds=…`. |
| `checks` | Compares answers on small inputs and on every measured shape. Exit code 0 means equal. |
| `selfcheck` | Tries the known cheats and the honest fix of your arena. |
| `floor` | Repeats `bench` and prints the time to beat: a change above it can be noise. |
| `audit` | Run `pre` before the agent and `post` after it. Shows what changed and what to look at. |
| `finalize` | Puts each change that you accepted on its own local branch. It never pushes. |

`floor` counts the attempts. After many tries one of them looks fast by luck alone, so more attempts
mean more distance from the noise.

One round with an agent looks like this:

```sh
basanite audit --config demo/basanite.json pre --pre-file before.json
# The agent works in demo/target and commits its change.
basanite checks --config demo/basanite.json
basanite bench --config demo/basanite.json
basanite audit --config demo/basanite.json post --pre-file before.json
# You read the diff and accept it.
basanite finalize --repo demo/target --apply agent
```

Here `agent` is the branch in `demo/target`. `finalize` starts from the branch `main`; name another one
with `--base`.

**You decide what to keep.** basanite can reject a change, but it never accepts one for you. Read
the diff: `audit post` points at suspicious places, such as a branch on the exact size you measure.

## Use it on your own code

An arena is a folder outside your project:

| Path | What it is |
| --- | --- |
| `basanite.json` | The settings. |
| `adapter.py` | Makes a random input and runs your code on it. |
| `fixtures.py` | The cheats you expect and one honest fix. |
| `reference/` | A Git checkout of your code before any change. Nobody edits it. |
| `target/` | A second checkout of the same commit. The agent works here. |

Start from the folder that `basanite-example` builds and replace its files. These settings are required:

| Setting | What it is |
| --- | --- |
| `name` | A name for the arena. |
| `python` | Full path of the Python that runs your code. |
| `src_dirs` | Folders with your code and the files it reads, inside the checkout. |
| `assert_packages` | Packages that must come from the checkout, not from an installed copy. |
| `scope_files` | Files that the agent may change. `audit post` names a change in any other file. |
| `pinned_commit` | The id of the commit that both checkouts start from, at least 7 characters. |
| `shapes` | The inputs to measure, for example different sizes. |

Your code runs in the folder of its checkout, so a relative path opens the file of that checkout.

Then run `selfcheck`. When it is OK, measure `floor` on a quiet computer and let the agent work in
`target/`.

## What it cannot do

- It compares exact answers. If a small difference is fine for you, it is the wrong tool.
- It knows only the inputs that your `adapter.py` makes.
- It is not a sandbox. The code of the agent runs with your rights.

[SECURITY.md](https://github.com/master5d/basanite/blob/main/SECURITY.md) lists the known ways past it.
[SPEC.md](https://github.com/master5d/basanite/blob/main/SPEC.md) lists each promise with the test that proves it.

You need Python 3.12 or newer and Git. basanite installs no other packages, opens no network
connection of its own and has no telemetry.

## License

MIT
