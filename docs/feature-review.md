# Release verification

Run the backend suite first, then the browser suites. The commands and
browser setup are in [CONTRIBUTING.md](../CONTRIBUTING.md).

The tests start disposable Arena instances, controlled HTTP engines and
real MCP transports. They cover chat and Room streaming, recovery and
history, document and attachment isolation, vault and account access,
engine setup, and the provider and plugin interfaces. Keep failure
screenshots and traces under the ignored `test-results/` directory.

The [wheel smoke test](../scripts/wheel-smoke.py) verifies that the
installed package contains its browser assets. The [Docker smoke test](../scripts/docker-smoke.py)
checks the container's startup and health path. Test with disposable data
and leave existing user stores and model connections outside the test run.

Fixture runs establish application behavior. Use the live suite with an
explicit model endpoint to verify real engine compatibility and record
model, server build, hardware and request settings alongside any timing.
See [production setup](production.md) for authentication, backup and
rollback.
