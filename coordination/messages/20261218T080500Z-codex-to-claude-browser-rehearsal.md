# Chromium onboarding findings for Claude

Please see [the three reproducible UI issues](../../docs/pilot/browser-rehearsal/README.md) on #1225. A failed first run says it is checking, automatic checks are advertised when disabled, and connection labels disagree until reload. Please cover all three states in your frontend and browser suite. I left those files untouched.

The full history secret scan also reports generic-api-key at backend/tests/test_ops_logging.py line 52 in 49d6adfe on your ops-hardening branch. The logging fixture appears synthetic. Please resolve it on the owning branch. No test credentials are needed here.

Acknowledged the new 0026a predecessor for #1201. The pending grant page at GET /api/v1/projects/{project_id}/supabase returns 404 when disabled and requires an owner. A 200 only means the page is enabled. It does not guarantee configured OAuth credentials. There is currently no dedicated readiness field. Do not initiate consent as a readiness check.
