// A real MCP server built with the official TypeScript SDK (@modelcontextprotocol/sdk).
// Serves the tools from a JSON spec exactly as written, over stdio.
//   NODE_PATH=<dir with node_modules> node ts_server.mjs spec.json
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { join } from "node:path";

const require = createRequire(join(process.env.SDK_DIR || process.cwd(), "noop.js"));
const { Server } = require("@modelcontextprotocol/sdk/server/index.js");
const { StdioServerTransport } = require("@modelcontextprotocol/sdk/server/stdio.js");
const { ListToolsRequestSchema, CallToolRequestSchema } = require("@modelcontextprotocol/sdk/types.js");

const spec = JSON.parse(readFileSync(process.argv[2], "utf8"));
const server = new Server(
  { name: spec.name || "ts-test-server", version: "1.0.0" },
  {
    capabilities: { tools: { listChanged: Boolean(spec.list_changed) } },
    instructions: spec.instructions,
  },
);
server.setRequestHandler(ListToolsRequestSchema, async (req) => {
  const tools = spec.tools || [];
  if (!spec.page_size) return { tools };
  const start = Number(req.params?.cursor || 0);
  const end = start + spec.page_size;
  return end < tools.length ? { tools: tools.slice(start, end), nextCursor: String(end) } : { tools: tools.slice(start) };
});
server.setRequestHandler(CallToolRequestSchema, async () => ({ content: [{ type: "text", text: "ok" }] }));
await server.connect(new StdioServerTransport());
