# Demo first application selection implementation plan

> **For agentic workers** use superpowers:subagent-driven-development. Steps use checkbox syntax for tracking.

**Goal** Let demo visitors choose their own sidebar before using an application.

**Architecture** Reuse the existing welcome dialog, session identity, shell rail and owner-scoped pins. Preserve the existing setup flow after first entry.

**Tech Stack** Nuxt 4, Vue, Nuxt UI, Vitest and Playwright.

**Spec** [اختيار تطبيقات منصة التجارب](../specs/2026-12-29-demo-first-apps-design.md)

## Global constraints

Only authenticated platform.is_demo sessions get the new default. Preserve feature and permission checks. Never write setup completion to represent a pin. No new storage or second modal. Support Arabic and English.

## Review focus

Check missing and empty pins separately, a saved subset after refresh, an owner change, a revoked application, and a narrow display with long labels. The empty case must expose editing and the full catalogue.

## Task 1. Sidebar preference

- [ ] In apps/web/app/composables/nav/__tests__/railPins.test.ts and composable tests check that missing demo pins give [], ordinary missing pins give all permitted IDs, saved [] stays empty, a saved subset drops unavailable IDs and a changed owner inherits nothing.
- [ ] Run the focused tests and observe the missing default fail.
- [ ] In apps/web/app/composables/nav/railPins.ts and apps/web/app/composables/useRailPins.ts use the current session flag to select the initial fallback. Expose replace(ids) to recheck permitted IDs and save into the existing cookie and shared state. Preserve toggling in /apps and the drawer.
- [ ] Verify the saved selection survives reload.

## Task 2. First screen

- [ ] In apps/web/app/components/setup/__tests__/SetupWizardModal.test.ts exercise fresh demo welcome, skip, selection, submit, return to edit and the unchanged ordinary welcome. Verify the 24-hour notice before the first action.
- [ ] In apps/web/app/components/setup/SetupWizardModal.vue and the existing welcome surface add the demo-only selection consuming allowed rail entries and the pin operation. Use setup locale files for «اختر تطبيقاتك», «ابدأ التجربة» and skip. Skip saves an empty choice. Respect previous choices and manual setup.
- [ ] Verify demo and ordinary sessions, empty edit access, keyboard, narrow and wide viewports, Arabic and English. Check that skip and save close the welcome without starting commercial setup.
- [ ] Coordinator runs integrated checks and policies, commits in the isolated lane and obtains independent review before publication.
