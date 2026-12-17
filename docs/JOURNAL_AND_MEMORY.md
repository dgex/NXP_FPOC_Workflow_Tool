# Resume and iteration

From the same demo workspace run `python "$F" workflow status`.
It checks the history, hashes and next phase. See [journal details](../skills/fpoc/references/journal_and_memory.md).

| Change | Reopen |
|---|---|
| SDK, board, feature or configuration | 0 |
| Hardware evidence | 1 |
| SDK example or application architecture | 3 |
| Pin or clock plan | 4 |
| Board configuration files | 6 |
| Baseline register evidence | 6.5 |
| Firmware | 7 |
| Hardware evidence for unchanged firmware | 7.5 |

Run `python "$F" workflow reopen 7` for a firmware change. Earlier records remain in the
history and downstream approvals must be renewed. A completed run can still have pending tests.
