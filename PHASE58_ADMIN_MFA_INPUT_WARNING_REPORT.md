# Phase 58 — Admin MFA Controlled-Input Transition

**Status:** Implementation and regression assertion added on an isolated branch; pull-request validation pending.

## Finding

Frontend CI output showed React's warning that an input changed from uncontrolled to controlled during the Admin MFA challenge test. The warning happened during the transition from the password login form to the MFA verification form.

The two conditional form branches rendered in the same position without distinct React keys. The first password-form input was therefore eligible for reconciliation with the controlled MFA-code input.

## Fix

- Give the password login form and MFA challenge form distinct stable keys so React remounts the form subtree when the authentication step changes.
- Extend the existing MFA workflow regression test to capture React console errors and assert that the uncontrolled-to-controlled warning is absent immediately after the challenge transition.
- Preserve the same validation, API calls, state handling, authentication flow, and return-to-password behavior.

## Validation

The Phase 42 product-quality workflow executes the existing full application test suite and TypeScript/Vite production build. The new assertion specifically covers the previously observed transition warning.

## Scope and safety

No backend, authentication API, MFA security policy, session/token logic, user account, Production data, database, environment variables, privacy flags, billing, or hosting configuration is changed.
