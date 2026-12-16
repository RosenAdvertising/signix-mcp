"""Replay each directory question in a fresh synthetic FlexAPI session."""

import json
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest
import respx
from mcp import Client

from signix_mcp.client import _parse_xml, qname
from signix_mcp.server import mcp
from tests.conftest import xml_response

ROOT = Path(__file__).resolve().parents[1]
CASES = _parse_xml((ROOT / "evals/workflows.xml").read_bytes())


def transaction(request):
    form = parse_qs(request.content.decode())
    xml = _parse_xml(form["request"][0].encode())
    if form["method"] == ["SubmitAjax"]:
        request_text = xml.findtext(".//" + qname("Request"))
        assert request_text is not None
        payload = json.loads(request_text)
        if payload["objectType"] == "QueryTransactionStatus":
            pending = xml.findtext(".//" + qname("DocumentSetID")) == "docset-2"
            body = {
                "state": "Pending" if pending else "Complete",
                "roles": {"P01": "Signed", "P02": "Waiting" if pending else "Signed"},
                "documents": ["PDF:1", "PDF:2"],
            }
        else:
            assert payload == {"objectType": "Document_Download", "documentId": "PDF:1"}
            body = {"length": 4050}
        data = f"<Response>{json.dumps(body)}</Response>"
    else:
        assert form["method"] == ["DownloadDocument"]
        data = "<Audit><Event>Signed</Event><Event>Signed</Event><Event>Completed</Event></Audit>"
        if xml.findtext(".//" + qname("ExcludeDocuments")) != "true":
            data += (
                "<PDF><ID>PDF:1</ID><Title>Letter</Title></PDF>"
                "<PDF><ID>PDF:2</ID><Title>Release</Title></PDF>"
            )
        if xml.findtext(".//" + qname("IncludeCertificateOfCompletion")) == "true":
            data += "<Certificate><Date>2026-11-19</Date></Certificate>"
    return httpx.Response(200, headers={"Content-Type": "text/xml"}, text=xml_response(data=data))


async def answer(client, case):
    async def read(name, **args):
        result = await client.call_tool(name, {"document_set_id": "docset-1", **args})
        assert not result.is_error
        return result.structured_content["data"]

    if case < 4:
        doc = "docset-2" if case == 2 else "docset-1"
        info = (await read("query_transaction_status", document_set_id=doc))["response"]
        if case == 0:
            return info["state"]
        if case == 1:
            return len(info["roles"])
        if case == 2:
            return next(role for role, state in info["roles"].items() if state == "Waiting")
        return info["documents"][0]
    if case in (4, 5, 8):
        files = await read(
            "download_completed_documents", include_certificate_of_completion=case == 8
        )
        if case == 4:
            return len(files["PDF"])
        if case == 5:
            return next(pdf["ID"] for pdf in files["PDF"] if pdf["Title"] == "Release")
        return files["Certificate"]["Date"]
    if case == 6:
        pdf = await read("download_single_document", document_id="PDF:1")
        return pdf["response"]["length"]
    audit = await read("download_transaction_audit", audit_data_format="xml")
    events = audit["Audit"]["Event"]
    return events[-1] if case == 7 else events.count("Signed")


@pytest.mark.parametrize("case", range(10))
async def test_workflow(configured_client, config, case):
    with respx.mock(assert_all_mocked=True) as router:
        router.post(config.base_url).mock(side_effect=transaction)
        async with Client(mcp) as client:
            assert str(await answer(client, case)) == CASES[case].findtext("answer")
        assert len(router.calls) == 1


async def test_readme_example(configured_client, config):
    example = (ROOT / "README.md").read_text().split("```json")[1].split("```")[0]
    with respx.mock(assert_all_mocked=True) as router:
        router.post(config.base_url).respond(
            200,
            headers={"Content-Type": "text/xml"},
            text=xml_response(data='<Response>{"state":"Complete"}</Response>'),
        )
        async with Client(mcp) as client:
            result = await client.call_tool(
                "query_transaction_status", {"document_set_id": "docset-1"}
            )
        assert not result.is_error
        assert result.structured_content == json.loads(example)
