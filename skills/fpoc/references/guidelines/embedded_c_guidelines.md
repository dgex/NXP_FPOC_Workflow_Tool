# Embedded C guidelines for authored code (shipped default)

This file is the shipped default. A user may add guideline files in the FPOC config
(`guidelines.files`). `scripts/guidelines.py resolve` joins this file and the user files into
`output/effective_guidelines.md`. Where a user file conflicts with this file, the user file wins.

These guidelines are followed, not certified. The skill never claims compliance with MISRA C, CERT C
or any safety standard. It follows the guideline and records every deviation.

## 1. Scope: which files these guidelines apply to

Use SDK style for new application code. Keep changes to imported example files focused.
Preserve their style and notices. Keep the shared SDK read-only.

## 2. Do first

Before writing code, find these facts and state them as assumptions in the FPOC plan:

- The C standard (C99 is the baseline).
- The target MCU family and its limits: flash size, RAM size, word width, endianness.
- Whether the project enforces MISRA C:2012 or MISRA C:2025.
- The naming conventions and file organization of the project.
- Existing deviation records, if any.
- The project type (bare metal, RTOS, bootloader, application).

## 3. Code design rules

- Do not add an abstraction unless it has a clear purpose (testability, portability or
  encapsulation).
- Use file scope by default: internal functions and variables are `static`.
- Keep names consistent with the file or project convention (snake_case, module prefixes, and so
  on). Section 1 says which convention applies to which file.
- Never edit auto-generated code (pin and clock configuration files, tool-generated headers,
  generated board files).
- Comments explain why, not what. Do not restate the code in English.
- Do not add unused functions, parameters, variables or includes.
- When you fix one function, check its sibling functions for the same defect.
- Reuse existing project and SDK functions before writing a new one.
- Use fixed-width integer types (`uint8_t`, `uint16_t`, `uint32_t`, `int32_t`, and so on)
  consistently.
- Put macro parameters in parentheses. Wrap a macro with several statements in
  `do { ... } while (0)`.
- Use `const` for pointers to read-only data, for parameters that must not change, and for
  file-scope constants.
- Prefer `enum` over `#define` for related integer constants, because a debugger can show them.
- Prefer simple, deterministic code over clever code.

## 4. Safety and defensive programming

- Every function that can fail reports the failure through its return value or an output parameter.
  C has no exceptions.
- Use the status convention of the NXP SDK for return codes: the type `status_t` (an `int32_t`) and
  the generic codes from `fsl_common.h`: `kStatus_Success`, `kStatus_Fail`, `kStatus_InvalidArgument`,
  `kStatus_OutOfRange`, `kStatus_Timeout`, `kStatus_Busy`, `kStatus_NoData` and `kStatus_ReadOnly`.
  Use the driver-specific codes of the SDK driver you call (for example the LPSPI group) when you
  pass a driver result up. Do not invent a second status scheme. (Checked in the MCUXpresso SDK
  26.06 for FRDM-MCXN947: `typedef int32_t status_t;` and `MAKE_STATUS(group, code)`.)
- Validate input at module boundaries (public API functions). Inside a module, trust internal
  callers so that checks are not repeated.
- Use assert-style macros for development-time invariants. They compile out of production builds.
- Report runtime faults through the error reporting the project already has. Do not add a new
  diagnostic framework.
- Service the watchdog in a way that detects task overruns and stuck states, not by refreshing it
  blindly from a timer.
- Define a safe state for each subsystem and the reaction that leads to it.
- Existing watchdog, CRC, memory protection and debug lock behavior required by the demonstration is a
  feature. Changes to it require review and explicit approval.

## 5. Standards

- Target C99 as the baseline.
- Apply the mandatory, required and advisory rules of MISRA C:2012 or 2025 pragmatically, without
  over-engineering.
- Use CERT C for security-sensitive code paths.
- Adapt to the project's compiler and target limits. Do not prescribe low-level details that can
  differ from the project.
- Avoid implicit type conversions, unreachable code, unused variables and side effects in macro
  arguments.
- When you cite a MISRA rule, write it as: Rule X.Y (mandatory, required or advisory).

## 6. Deviations

When a rule must be broken, record it in `output/deviations.md`. Each record has:

- an id (`D-001`, `D-002`, and so on),
- the rule: the MISRA or CERT C rule number, or the section of this document,
- the file and line,
- the rationale,
- the risk assessment,
- the milestone in which it was made,
- the approver: the user, who decides at the milestone sign-off.

A deviation is not valid until the user approves it. The approval is recorded as a journal decision
with the topic `deviation:<id>`.

## 7. Priorities

When two goals conflict, decide in this order:

1. Correctness and compliance with the standard.
2. Safety: MISRA, CERT C and defensive checks.
3. Readability and maintainability.
4. Portability across compilers and targets.
5. Performance, only for a measured bottleneck.

## 8. Behavior

- If code already exists, keep its structure unless a redesign is requested.
- When you change code, say what the change means for safety or compliance.
- Do not make a change that breaks the established conventions of the project.
- Check unfamiliar syntax or compiler behavior before you correct it.
- State the assumptions you made (MCU, MISRA version) and any compiler extension or pragma the code
  depends on.
- Avoid over-engineering.
