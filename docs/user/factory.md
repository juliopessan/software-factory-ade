# Factory

The Factory page shows what is waiting on you and where each Software Factory card stands, for the
project you pick. Open it from the sidebar or with "Abrir Factory" in the command palette. The page
is in Portuguese.

**Precisa de você** lists pull requests waiting for your review and merge, blocked cards, open
follow-ups, and card files that could not be read. **Quadro** shows every card by column.

Good to know:

- The board lives on the machine that runs the project. It is not shared through Git, so another
  machine or a fresh worktree can show a different or empty board.
- The page is read-only. Approve, unblock, and close follow-ups through the Factory, and merge on
  GitHub.
- After you merge a pull request, its item stays until the Factory records the merge.
- Very large boards show only the newest cards, and the page says how many card files were left out.
