# HyperFame ChatGPT Native MCP Bridge

## Purpose

Expose HyperFame's native Headless production tools through the existing
authenticated ChatGPT MCP tunnel without replacing the Windows automation
tools or creating a second tunnel.

## Active MCP entry point

The ChatGPT tunnel starts:

`hyperfame.modules.ai_video_studio.powershell_mcp.server`

That FastMCP server now registers both tool groups:

- Existing Windows automation and browser/UI control tools.
- Native tools returned by `hyperfame.modules.headless_mcp.server.create_registry()`.

The bridge is implemented in
`hyperfame.modules.headless_mcp.fastmcp_bridge`.

## Tool counts

The native registry exposes at least 109 tools in the normal configuration:

- 30 core/project/media tools.
- 33 available headless-engine tools.
- 46 headless-production/editing tools.

The 11 native export/preview tools remain provider-gated. When the original
Concat export/preview provider is installed and all 11 capabilities are
available, the native registry may expose 120 tools.

The existing Windows automation server currently contributes 46 tools.
There are no name collisions between the existing automation catalogue and
the native Headless catalogue.

## Execution and schemas

- Native tools use the same registry, services, workspace authorization and
  revision validation as the standalone Headless MCP server.
- Native handlers execute in worker threads so long-running jobs do not block
  the FastMCP event loop.
- Original JSON Schemas are preserved for MCP clients, including required
  fields, enums, bounds, constants and nested properties.
- Native image blocks are converted to FastMCP image content.
- Tool registration fails loudly if fewer than 109 native tools are available
  or if a name collides with an existing automation tool.
- The standalone stdio entry point
  `hyperfame.modules.headless_mcp` remains available for native-only clients.

## Local Codex registration

The Studio's **Test MCP server** action verifies the combined endpoint and
checks that all available native tool names are discoverable. **Register in
Codex** now writes the fully qualified HyperFame module and sets the working
directory to the Python `src` root, ensuring the `hyperfame` package imports
correctly.

Restart the connected MCP host after registration so it reloads the updated
tool catalogue.

## ChatGPT tunnel

The authenticated tunnel already launches the same fully qualified
`hyperfame.modules.ai_video_studio.powershell_mcp.server` module. It therefore
receives the combined tool catalogue automatically after the desktop
application is updated and the tunnel/server is restarted. No additional
public listener or second tunnel is required.

Keep the tunnel authenticated, retain tool approval prompts, and do not expose
the local MCP process directly to the public internet.

## Verification

The Headless MCP CI workflow checks:

1. Native registry registration.
2. Combined FastMCP tool discovery, including the existing Windows tools.
3. A real read-only `concat_version` invocation through the combined server.


## Timeout and long-operation handling

- The Codex registration startup window is 120 seconds to allow the combined
  native registry and Windows tools to initialize.
- PowerShell commands default to 180 seconds. The default maximum is 600
  seconds; operators can tune `POWERSHELL_MCP_TIMEOUT` and
  `POWERSHELL_MCP_MAX_TIMEOUT` in the server environment.
- Browser tool waits default to 150 seconds, and Playwright navigation,
  snapshot, click and fill actions default to 60 seconds. These are configurable
  with `POWERSHELL_MCP_BROWSER_TIMEOUT` and
  `POWERSHELL_MCP_BROWSER_ACTION_TIMEOUT_MS`.
- Long HyperFrames rendering, GPU ZIP preparation and narration already use
  background job IDs with status/cancellation tools. Multi-step computer
  workflows can use `run_verified_workflow_start`,
  `run_verified_workflow_status` and `run_verified_workflow_cancel`; the
  original synchronous workflow tool remains available.
- An MCP host's own per-call deadline is client-side configuration and cannot
  be raised by the server. Background job APIs avoid holding a single tool call
  open while lengthy work continues.
