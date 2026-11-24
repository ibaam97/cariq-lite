---
name: frontend
description: Build and maintain the CarIQ Lite React frontend. Use for frontend UI, routing, API integration, accessibility, styling, and frontend tests.
---

# CarIQ Lite frontend

## Stack and scope

- Use the existing React, TypeScript, Vite, React Router, and plain CSS stack.
- Keep changes within `frontend/` unless the requested behavior requires a coordinated API contract change.
- Keep the product focused on registration/login, cars, PDF manual upload and status, vehicle chat with an optional photo, and diagnosis results with sources and review status.
- Do not add a UI framework, state-management library, streaming, or features listed as out of scope in [`../../../AGENTS.md`](../../../AGENTS.md).

## Existing patterns

- Put route-level screens in `frontend/src/pages/`, reusable UI in `frontend/src/components/`, and API access/types in `frontend/src/api/`.
- Use `react-router-dom` for navigation and the existing protected-route pattern in `App.tsx`.
- Use the `api` methods and response types from `src/api/client.ts`; do not call `fetch` directly from pages or components. API paths are relative to `/api`, with Vite proxying in development and CloudFront routing in production.
- Backend JSON uses `snake_case`. Keep the generated OpenAPI types in `src/api/schema.d.ts` in sync by running `npm run gen:api` when backend response schemas change; do not hand-edit generated types.
- Reuse the global classes and CSS variables from `src/index.css`. Keep page-specific styles in the existing CSS files and preserve responsive layouts.
- Use the existing loading, error, empty-state, and status presentation patterns. Surface actionable request errors with `toErrorMessage` or the existing `ApiError` handling; do not hide failed requests behind success-shaped defaults.

## Safety and UX requirements

- Treat all model-produced content as untrusted. Render Markdown with `react-markdown` without raw HTML; never use `dangerouslySetInnerHTML` or add `rehype-raw`.
- Keep diagnosis sources, confidence, `needs_review`, review reasons, and blocked-result handling visible. Never render withheld diagnosis content or sources for a blocked result.
- Client-side validation is for usability only. The backend remains authoritative for ownership, limits, and input enforcement.
- Label form controls, use semantic elements, provide accessible status/error feedback, and ensure interactive actions work by keyboard.
- Clean up resources created by the UI (such as object URLs and timers) when no longer needed, and avoid updating state after an async screen has unmounted.

## Verification

Run the frontend checks from `frontend/`:

```bash
npm run build
npm run lint
npm test
```

Add focused tests for new or changed frontend behavior using the existing Vitest and Testing Library setup.
