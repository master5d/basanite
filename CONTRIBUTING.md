# Contributing

One person maintains this project, so the rules are short.

- **Issues are welcome.** The best issue is a wrong or slow change that basanite accepts, with an
  arena that shows it. Remove private code and names first.
- **Pull requests are not accepted by default.** Open an issue first. A pull request without an
  agreed issue is closed without a review.
- **There is no promised response time.**
- **Report a security problem in private.** [SECURITY.md](SECURITY.md) says how.

The MIT licence lets you fork the project and change it as you like.

## Run the tests

You need Python 3.12 or newer, Git and a copy of this repository. Run the commands in its top folder.

```sh
python -m pip install pytest
python -m pytest
```

The tests build arenas in a temporary folder. They need no network.
