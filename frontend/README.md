# CarIQ Lite frontend

The React + TypeScript app calls the FastAPI service through relative `/api`
URLs. Vite proxies these requests to `http://localhost:8000` during development;
production uses the same path through CloudFront.

The Account page stores explicit experience, unit, and guidance-length
preferences. These change interface labels, optional guidance and vehicle
mileage units, not diagnosis prose or safety decisions.

## Local development

1. From the repository root, start the API and PostgreSQL with
   `docker compose up --build` (configure the required local values in `.env`).
2. In this directory, install dependencies and start Vite:

   ```bash
   npm install
   npm run dev
   ```

3. Keep the API reachable at `http://localhost:8000` for frontend API calls and
   OpenAPI type generation.

## API types and checks

Regenerate the checked-in API types whenever backend response schemas change:

```bash
npm run gen:api
npm run build
npm test
```

`gen:api` reads `http://localhost:8000/api/openapi.json`. The UI renders model
text with `react-markdown` and does not enable raw HTML.
