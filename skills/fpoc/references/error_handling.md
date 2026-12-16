# Recovery

Use workflow status to locate the first unresolved check. A failed advance leaves the current
phase open. Reopen the earliest changed phase before retrying. Do not edit journal records.
Check build.log, CMakeCache.txt and compile_commands.json for target mismatches. Reconfigure a
clean build after toolchain or SDK changes. Regenerate board files through fpoc-pin-clock-config.
Stop debugging at the configured budget and report evidence. Never convert a failed test to pending.
