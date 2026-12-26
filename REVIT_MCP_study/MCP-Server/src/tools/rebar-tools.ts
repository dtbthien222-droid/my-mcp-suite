import { Tool } from "@modelcontextprotocol/sdk/types.js";

export const rebarTools: Tool[] = [
    {
        name: "create_native_rebar",
        description: "Creates a 200x500 concrete beam and populates it with native rebars (longitudinal and stirrups).",
        inputSchema: {
            type: "object",
            properties: {},
            required: []
        }
    }
];
