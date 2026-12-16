"""Cross-check the public release files and the discovery surface."""

import json
import re
from pathlib import Path

from mcp import Client
from mcp.types import TextResourceContents

from signix_mcp import __version__
from signix_mcp.server import mcp

ROOT = Path(__file__).resolve().parents[1]
WRITES = {
    "submit_transaction",
    "update_signer_email",
    "resend_signer_pickup_email",
    "suspend_transaction",
    "resume_transaction",
    "confirm_document_download",
}


async def test_wire_fields_and_documented_catalog():
    readme = (ROOT / "README.md").read_text()
    async with Client(mcp) as client:
        tools = (await client.list_tools()).tools
        prompts = (await client.list_prompts()).prompts
        resources = (await client.list_resources()).resources
        ref = await client.read_resource("signix://reference/workflows")
        assert isinstance(ref.contents[0], TextResourceContents)
        assert ref.contents[0].text.strip()
    listings = {
        "tools": {t.name for t in tools},
        "prompts": {p.name for p in prompts},
        "resources": {str(r.uri) for r in resources},
    }
    for kind, names in listings.items():
        table = readme.split(f"<!-- {kind}:start -->")[1].split(f"<!-- {kind}:end -->")[0]
        rows = re.findall(r"^\| `([^`]+)` \|", table, re.MULTILINE)
        assert sorted(rows) == sorted(names)
    assert listings["tools"] >= WRITES
    for tool in tools:
        assert re.fullmatch(r"[a-z][a-z0-9_]{2,63}", tool.name)
        assert tool.title and "_" not in tool.title
        write = tool.name in WRITES
        assert ("confirm" in tool.input_schema["properties"]) is write
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is not write
        assert tool.annotations.destructive_hint is write
        assert tool.annotations.open_world_hint is True
    assert all(r.name and r.title and r.description for r in resources)
    assert all(p.title and p.description for p in prompts)


def test_registry_metadata():
    info = json.loads((ROOT / "server.json").read_text())
    (package,) = info["packages"]
    assert info["name"] == "io.github.rosenadvertising/signix-mcp"
    assert package["identifier"] == "signix-mcp"
    assert package["transport"]["type"] == "stdio"
    assert package["version"] == info["version"] == __version__ == mcp.version
    env = {var["name"]: var for var in package["environmentVariables"]}
    example = (ROOT / ".env.example").read_text()
    assert env.keys() == set(re.findall(r"^([A-Z_]+)=", example, re.MULTILINE))
    assert env["SIGNIX_PASSWORD"]["isSecret"] and env["SIGNIX_PASSWORD"]["isRequired"]
