# Phase 68 — Tailwind CSS 4.3.5 Migration

**Status:** Tailwind v4 migration prepared on current master; protected CI validation pending.

## Changes

- Upgrade Tailwind CSS from 3.4.19 to 4.3.5.
- Add the separate `@tailwindcss/postcss` 4.3.5 integration package.
- Switch the PostCSS configuration from the removed Tailwind v3 PostCSS entry to `@tailwindcss/postcss`.
- Replace the three v3 `@tailwind` directives with the v4 `@import "tailwindcss"` entry point.
- Migrate the existing custom theme tokens from the JavaScript/TypeScript config into CSS-first `@theme inline` declarations, preserving the existing HSL CSS variables, semantic color names, radii and font stacks.
- Preserve class-based dark mode via `@custom-variant dark`.
- Remove the obsolete `tailwind.config.ts` file so there is one authoritative theme definition.
- Synchronize package.json and package-lock.json for Tailwind's PostCSS, native oxide, Lightning CSS and platform-specific optional dependencies.

## Compatibility and visual-safety approach

The previous dependency-only Tailwind v4 PR failed because Tailwind 4 no longer exposes `tailwindcss` itself as the PostCSS plugin. This migration addresses that failure directly and also migrates the framework entry point and theme configuration rather than attempting to load the legacy TypeScript config through v4's JavaScript-only `@config` compatibility directive.

The existing root and dark-mode CSS custom properties are kept unchanged. All former configuration theme keys are represented in the CSS theme layer so existing utilities such as `bg-background`, `text-foreground`, `border-border`, `ring-ring`, `rounded-lg`, `font-sans` and `font-mono` continue to resolve.

## Validation gate

Do not merge unless the updated-base PR passes:

- Frontend component/workflow tests.
- TypeScript project check and production Vite build.
- Existing bundle-budget guard.
- Backend security/tenant/memory/product quality gate.
- npm and Python dependency/static security audits.
- Python and JavaScript/TypeScript CodeQL.

The existing PR #37 dependency-only attempt is not merged; this new PR supersedes it only after complete current-master validation.

## Scope and safety

Only frontend development dependencies, Tailwind/PostCSS configuration, the global CSS entry/theme and this report change. No React application logic, backend routes, API schemas, authentication, database, secrets, environment variables, Render/Vercel configuration, memory/privacy flags or paid services are modified.

## Official migration references

- PostCSS installation: https://tailwindcss.com/docs/installation/using-postcss
- v4 upgrade guide: https://tailwindcss.com/docs/upgrade-guide
- CSS functions and directives: https://tailwindcss.com/docs/functions-and-directives
