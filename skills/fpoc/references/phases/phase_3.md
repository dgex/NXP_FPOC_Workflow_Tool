# Phase 3 — Application planning

Follow fpoc-application-planner. Run its scripts/examples.py --find KEYWORDS to shortlist candidates. Write output/application_plan.json. Check each example against the
selected SDK release and exact board/core. The phase check resolves effective_guidelines.md.
Read it before implementation and include user-specific constraints in the review.

With planning documents, read the current document_review.json and the cited pages before
selecting examples. For each affected feature add document_decisions to application_plan.json.
Map each finding ID to a concrete design or test decision. For example, use
`"document_decisions": {"D1": "Use the SDK debug console at startup and capture UART after reset."}`
Cover every finding. Explain a no-change decision against the closest feature when a document
is out of scope. Apply coding rules to the proposed design. Omit the field without documents.
Phase 3 generates output/document_decisions.md from these decisions and the cited findings.
