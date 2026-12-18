# Playwright E2E Tests - Quick Start

Get started with smoke tests in 3 minutes.

## 1. Install Dependencies

```bash
make portal-build              # from the repo root: docs/assets/dist/ is not in git (#3738); without it every tool page 404s
cd tests/e2e
npm install
npx playwright install chromium
```

## 2. Run Tests

```bash
# All tests (default: headless)
npm test

# Interactive UI mode (recommended for first run)
npm run test:ui

# One spec file
npx playwright test tenant-manager.spec.ts
```

## 3. View Results

```bash
# HTML report
npx playwright show-report

# Artifacts in test-results/
ls test-results/
```

## Common Workflows

### Development (add/modify tests)

```bash
# Interactive mode with time-travel debugging
npm run test:ui

# Single file
npx playwright test portal-home.spec.ts

# Specific test
npx playwright test portal-home.spec.ts -g "should load portal"

# Watch mode (re-run on file change)
npx playwright test --watch
```

### Debugging Failures

```bash
# Debug mode with DevTools
npm run test:debug

# Headed mode (see browser)
npm run test:headed

# Verbose logging
npm test -- --verbose

# Show all debug output
DEBUG=pw:api npm test
```

### CI Simulation

```bash
# Run like CI (CI=true: 1 retry, 4 workers; the config starts the portal server)
CI=true npm test
```

## What is there

```bash
npx playwright test --list       # every spec file and test
ls fixtures/                     # shared helpers; what each one does: README.md "Fixture contracts"
```

## Key Commands

| Command | Purpose |
|---------|---------|
| `npm test` | Run all tests headless |
| `npm run test:ui` | Interactive mode (best for dev) |
| `npm run test:headed` | Run with visible browser |
| `npm run test:debug` | Debug with DevTools |
| `npx playwright show-report` | View test results |
| `npm run test:critical` | Run @critical tag tests |

## Configuration

Edit `playwright.config.ts` to:
- Change base URL: `baseURL: 'http://custom-url:8080'`
- Add browsers: uncomment firefox/webkit in `projects`
- Adjust timeout: `timeout: 60 * 1000`

Or use environment variables:

```bash
BASE_URL=http://localhost:3000 npm test
CI=true npm test
```

## Troubleshooting

**Q: "Port 8080 in use"**

A server already listening on 8080 is reused as the portal (`reuseExistingServer` in
playwright.config.ts). If it is something else, stop it; the config then starts the portal.

**Q: "Element not found"**
```bash
# Use UI mode to inspect selectors
npm run test:ui

# Check if element exists
npx playwright test portal-home.spec.ts --debug
# Then in DevTools console: document.querySelectorAll('.tool-card')
```

**Q: "Test timeout"**
```bash
# Increase timeout in playwright.config.ts
timeout: 60 * 1000  // 60 seconds

# Or for single test
npx playwright test --timeout=60000
```

**Q: "Can't connect to localhost:8080"**
```bash
# The config starts it with `npm run serve:portal`; run that alone to see why it fails
npm run serve:portal
```

## Next Steps

1. Read [README.md](README.md) for full documentation
2. Tool pages: start from `loadPortalTool` / `runToolSmokeChecks` ([fixtures/portal-tool-smoke.ts](fixtures/portal-tool-smoke.ts))
3. tenant-manager: answer tenant-api with `mockTenantApi` ([fixtures/tenant-api.ts](fixtures/tenant-api.ts)); every answer is checked against the API spec
4. Add `@critical` tag to mark tests for smoke suite
5. Use `npm run test:ui` for interactive development

## Support

- **Playwright Docs**: https://playwright.dev
- **Project Docs**: ../../docs/
- **Test Playbook**: ../../docs/internal/testing-playbook.md
