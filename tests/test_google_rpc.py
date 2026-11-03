import json
from local_notebook.google.rpc import GoogleRPCClient
from local_notebook.google.identifiers import get_rpc_identifiers, set_rpc_override


def test_rpc_request_encoding():
    client = GoogleRPCClient(cookies={})
    encoded = client.encode_request("wXbhsf", ["arg1", 123])
    parsed = json.loads(encoded)
    assert isinstance(parsed, list)
    assert parsed[0][0][0] == "wXbhsf"
    inner_payload = json.loads(parsed[0][0][1])
    assert inner_payload == ["arg1", 123]


def test_rpc_response_decoding():
    client = GoogleRPCClient(cookies={})
    sample_payload = [["nb_123", "My Quantum Notes"]]
    serialized_inner = json.dumps(sample_payload)
    escaped_inner = serialized_inner.replace('"', '\\"')
    google_envelope = ")]}'\n120\n[[\"wrb.fr\",\"wXbhsf\",\"" + escaped_inner + "\",null,null,null,1]]\n"
    
    decoded = client.decode_response(google_envelope, "wXbhsf")
    assert decoded is not None
    assert decoded[0][0] == "nb_123"
    assert decoded[0][1] == "My Quantum Notes"


def test_rpc_identifiers_and_overrides():
    ids = get_rpc_identifiers()
    assert "LIST_NOTEBOOKS" in ids
    assert ids["LIST_NOTEBOOKS"] == "wXbhsf"
