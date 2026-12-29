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
- Everything that a user or the owner does is kept with who did it, when, and how it was before and after, for a history and
  undo later. `photocollab/history.py` does this for every change made in `Database.write()`. A new request that changes
  something goes in `ACTIONS` there and gets a step in `tests/test_history.py`, and a new table or column that people change
  goes in `KEPT`. If the owner or a user should be able to undo it in the history, its name also goes in `OWNER` or `USER` in
  `photocollab/undoing.py`, and `tests/test_undoing.py` then checks that undoing it brings back everything.
  Replace only the rows that differ, so that the record says what really changed. Work that the app does by itself says so with
  `history.by_app`.
- Everything that anyone but the owner changes waits for the owner, who approves, modifies or ignores it. The user who made the
  change sees it as done at once, other users see that it waits, and nothing is final or written into a file before the owner
  approves. `photocollab/review.py` does this: what waits goes in `suggestions`, `album_changes`, `person_changes` or `event_changes`, `show_own` lays it over
  what the user sees, and pages for users read with `seen_by(user)`. A new request that users can do goes in `WAITS` there.
  The owner of this repository decided what does not have to wait: comments, messages between users, and making a new album.
  Changing an album does wait. Those, a user's own account and taking back one's own change are in `FREE`. Add nothing to it
  without asking. `test_nothing_a_user_does_is_final_before_the_owner_approves` checks all of this.
- The originals are never changed. Everything is done to the copies. The import folder is the only exception: photos in it are
  moved into the library, so that is the only copy. `photocollab/inbox.py` removes a file there only after the library has it on
  disk and in the database, and never deletes any other file, except what computers leave in every folder, such as `.DS_Store`,
  when that is all that is left in a folder that was emptied. Photos with `moved` have no original.
