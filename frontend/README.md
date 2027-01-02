# Fairfax RideSharing — frontend

React 18 + TypeScript (strict) + Vite. Talks to the existing FastAPI JSON
API in `../backend` (see `docs/BUILD_PLAN.md` Phase 1 for the full plan).

## Scripts

```
npm run dev        # local dev server
npm run lint        # oxlint
npm run typecheck    # tsc, no emit
npm run test        # vitest
npm run build        # typecheck + production build
```

## Stack

- React Router for pages
- TanStack Query for API calls
- react-hook-form + zod for forms (added once the Post-a-ride page lands)
- CSS Modules, with shared design tokens as CSS variables in
  `src/styles/tokens.css` — no UI kit
- Vitest + React Testing Library for component tests

## Status

Only the Home page exists so far. Post a ride, Browse, My request, Report
a problem and the optional map are still to come — see `TASKS.md` task 87.
