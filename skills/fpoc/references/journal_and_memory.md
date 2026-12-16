# Local history and lessons

output/.fpoc/journal.jsonl records hash-chained events. run_state.json is a derived summary.
Use workflow status and workflow reopen PHASE. Reopening invalidates that phase and later
approvals, retaining the original history. Fix any earlier changed file at its owning phase.
Record significant decisions with journal.py decision --topic NAME --question TEXT --answer TEXT.
Use assumption with the same options for unresolved facts. Never invent decisions.
The hash chain detects accidental edits. It is a local engineering record, not authentication.

Memory defaults to disabled. When enabled use memory.py search against the configured local
repository. Confirm each result against current hardware. Use memory.py propose --help for local
candidates. Only end_to_end with verified validation is a verified milestone. Apply scrub_terms,
remove identifiers and inspect the result. Obtain separate explicit permission before any sync,
publication or push. A local lessons.md is sufficient for phase 9.
