# Working on PhotoCollab

- This repository is public. Never put names of family members, folders, servers or other private details in code,
  tests, commit messages or documents.
- Every push to `main` publishes an image that people install. Before each one:
  1. Raise `__version__` in `photocollab/__init__.py`: always the last number only, also for new features, such as
     0.9.1 to 0.9.2. The app is in early development, and only the owner of this repository decides on a bigger step.
  2. Add that version at the top of `RELEASES.md`, with the date and what is new, changed and fixed, in plain
     language for the people who use the app. A test checks that both have the same version.
  3. Pushes that change nothing in the image can have `[skip ci]` in the commit message instead.
- Leave the version in `pyproject.toml` alone. Changing that file makes everyone download the models again.
- Work that runs in the background must be safe to stop at any moment. `tests/test_restarts.py` stops each job at many
  moments; `STOPS=100000 uv run pytest -n 4 tests/test_restarts.py` tries every one.
- A face that somebody named, confirmed or removed only changes when the user asks for it. Work that runs by itself may
  only name faces without a name. `test_only_the_user_changes_a_confirmed_face` checks this.
- The originals are never changed. Everything is done to the copies.
