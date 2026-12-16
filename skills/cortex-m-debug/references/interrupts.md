# Interrupts & NVIC Debugging (Cortex-M)

"My interrupt never fires" (or fires twice, or fires forever) is one of the most common MCU
symptoms. Almost every case is one of a handful of misconfigurations. Work this checklist in order -
each step reads a specific register so you can prove where the chain breaks.

## The interrupt delivery chain

For a peripheral IRQ to reach your handler, every link below must be true. Debug by checking them in
this order; the first one that's false is your bug.

```
Peripheral generates IRQ  ->  IRQ enabled in NVIC (ISER)  ->  not masked (PRIMASK/BASEPRI)
  ->  priority high enough  ->  vector table entry correct (VTOR)  ->  handler runs & clears source
```

## NVIC checklist

| # | Check | Register / how |
| --- | --- | --- |
| 1 | Is the IRQ enabled? | `NVIC->ISER[n]` bit for the IRQ must be 1. If not, enable it (`NVIC_EnableIRQ`). |
| 2 | Is it pending but not firing? | `NVIC->ISPR[n]` - if the pending bit is set but the handler never runs, it's a priority/masking issue (steps 3-4). |
| 3 | Is it stuck active? | `NVIC->IABR[n]` - if the active bit is stuck, a previous ISR returned improperly or is looping. |
| 4 | Is the priority right? | `NVIC->IPR[n]`. Also check **BASEPRI**: if BASEPRI is non-zero it masks every IRQ at or below that priority. Remember Cortex-M priority is *inverted* - a **lower** numeric value is **higher** priority, and only the upper N bits are implemented (`__NVIC_PRIO_BITS`), so `0x20` and `0x3F` may be the same level. |
| 5 | Is the vector table correct? | `SCB->VTOR` must point at your table (usually relocated to RAM). The handler address at `VTOR + (IRQn+16)*4` must be your ISR **with bit 0 = 1** (Thumb). An even address there causes INVSTATE/HardFault on entry. |
| 6 | Are interrupts globally enabled? | **PRIMASK** bit 0 = 1 masks *all* maskable interrupts. A stray `__disable_irq()` / unbalanced critical section leaves them off. Call `__enable_irq()`. Also **FAULTMASK**. |
| 7 | Is the peripheral actually asserting? | Check the peripheral's own interrupt-enable bit *and* its status/flag register. The peripheral must have both the event and its interrupt output enabled. |

## Common interrupt bugs and their signatures

| Symptom | Root cause | Fix |
| --- | --- | --- |
| ISR never fires, pending bit never sets | Peripheral interrupt output not enabled, or wrong IRQ number | Enable the peripheral's IRQ-enable bit; verify the IRQn matches the vector table slot |
| ISR never fires, but ISPR pending bit **is** set | Masked by PRIMASK/BASEPRI, or a higher-priority handler never returns | Clear PRIMASK; check BASEPRI; make sure higher-priority ISRs return |
| ISR fires once then never again | Handler didn't clear the peripheral flag / W1C status bit | Clear the interrupt source in the ISR (write-1-to-clear or read-to-clear as the RM specifies) |
| ISR fires continuously (interrupt storm) | Flag not cleared, or cleared too late (write buffered, not visible before return) | Clear the flag *early* in the ISR and add a `__DSB()` before returning so the clear is visible |
| HardFault on ISR entry (INVSTATE) | Vector table entry has Thumb bit clear, or table misaligned | Ensure ISR addresses have LSB=1; align the vector table per the RM (VTOR alignment requirement) |
| Wrong ISR runs | Duplicate/weak `Default_Handler` alias, or table not relocated so old vectors used | Verify VTOR and that your strong handler overrides the weak default |
| Priority inversion / lower-prio starves higher | Misunderstanding inverted priority numbering or too few priority bits | Recompute using `__NVIC_PRIO_BITS`; remember lower number = higher priority |

## RTOS-specific notes

- On FreeRTOS-based apps, ISRs that call FreeRTOS APIs must use the `...FromISR` variants and must run
  at or below `configMAX_SYSCALL_INTERRUPT_PRIORITY`. An ISR at a *higher* priority than that calling
  a FreeRTOS API corrupts the kernel and often shows up later as a HardFault, not at the ISR itself.
- `configASSERT` failures firing from an ISR usually mean a priority above the syscall ceiling.

## Multicore interrupt routing

On heterogeneous / multicore SoCs, an inter-core interrupt (MSI/MRU/MSCM mailbox) must additionally
be routed to the target core:
- Verify the mailbox IRQ is present in the *target* core's interrupt-controller config and enabled in
  that core's `NVIC->ISER`.
- If the ISR fires repeatedly, the mailbox/MSI wasn't cleared - clear it in the ISR (see the MRU/MSI
  section of `common-issues.md`).
- For IRQ-steering fabrics (IrqSteer), confirm the steering enable bit for that IRQ is set.

## For Cortex-A / Cortex-R (GIC) - when a mixed SoC is involved

If the same SoC has A/R cores, their interrupts go through the GIC, not the NVIC:
1. GIC distributor enabled - `GICD_CTLR` bit 0.
2. SPI enabled - `GICD_ISENABLER[n]`.
3. Routed to this core - `GICD_ITARGETSR[n]` (GICv2) or affinity routing (GICv3).
4. CPU interface enabled - `GICC_CTLR` (GICv2) or `ICC_IGRPEN1_EL1` (GICv3).
5. Priority mask permits it - `GICC_PMR` / `ICC_PMR_EL1` must be numerically higher than the IRQ priority.
