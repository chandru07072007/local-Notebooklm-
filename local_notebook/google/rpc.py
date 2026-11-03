"""Google Boq batchexecute RPC protocol encoder and decoder."""
import re
import json
import urllib.parse
from typing import Any, Dict, List, Optional
import requests
from local_notebook.config import NOTEBOOKLM_BASE_URL, BATCHEXECUTE_URL


class GoogleRPCClient:
    def __init__(self, cookies: Dict[str, str]):
        self.cookies = cookies
        self.session = requests.Session()
        self.session.cookies.update(cookies)
        self.csrf_token: Optional[str] = None
        self.headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
            ),
            "X-Same-Domain": "1",
            "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
            "Origin": NOTEBOOKLM_BASE_URL,
            "Referer": f"{NOTEBOOKLM_BASE_URL}/",
        }

    def fetch_csrf_token(self) -> str:
        """Extracts the SNlM0e CSRF token from NotebookLM homepage."""
        if self.csrf_token:
            return self.csrf_token

        resp = self.session.get(NOTEBOOKLM_BASE_URL, headers=self.headers, timeout=15)
        resp.raise_for_status()

        match = re.search(r'"SNlM0e":"([^"]+)"', resp.text)
        if match:
            self.csrf_token = match.group(1)
            return self.csrf_token
        
        # Fallback check
        match_wiz = re.search(r'\["SNlM0e",null,"([^"]+)"\]', resp.text)
        if match_wiz:
            self.csrf_token = match_wiz.group(1)
            return self.csrf_token

        raise ValueError("Could not extract Google SNlM0e CSRF token. Cookies may have expired.")

    def encode_request(self, rpc_id: str, payload_args: Any) -> str:
        """Encodes arguments into the f.req batchexecute format."""
        inner_json = json.dumps(payload_args, separators=(",", ":"))
        envelope = [[[rpc_id, inner_json, None, "generic"]]]
        return json.dumps(envelope, separators=(",", ":"))

    def decode_response(self, response_text: str, expected_rpc_id: str) -> Any:
        """Parses Google's batchexecute response envelopes and extracts payload."""
        # Strip anti-hijacking prefix
        clean_text = response_text
        if clean_text.startswith(")]}'"):
            clean_text = clean_text[4:].strip()

        # Split chunks by length prefix pattern or line blocks
        lines = clean_text.splitlines()
        for line in lines:
            line = line.strip()
            if not line or line.isdigit():
                continue
            try:
                data = json.loads(line)
                if isinstance(data, list):
                    for item in data:
                        if isinstance(item, list) and len(item) >= 3:
                            header, rpc_id, payload_str = item[0], item[1], item[2]
                            if header == "wrb.fr" and (rpc_id == expected_rpc_id or expected_rpc_id == "*"):
                                if payload_str:
                                    return json.loads(payload_str)
            except Exception:
                continue

        # If direct chunk extraction failed, try entire body json parse
        try:
            parsed = json.loads(clean_text)
            return parsed
        except Exception:
            pass

        return None

    def execute_rpc(self, rpc_id: str, payload_args: Any) -> Any:
        """Sends a batchexecute request to Google NotebookLM."""
        csrf_token = self.fetch_csrf_token()
        encoded_req = self.encode_request(rpc_id, payload_args)

        params = {
            "rpcids": rpc_id,
            "source-path": "/",
            "hl": "en",
            "_reqid": "100000",
            "rt": "c",
        }

        form_data = {
            "f.req": encoded_req,
            "at": csrf_token,
        }

        resp = self.session.post(
            BATCHEXECUTE_URL,
            params=params,
            data=form_data,
            headers=self.headers,
            timeout=30
        )
        resp.raise_for_status()

        result = self.decode_response(resp.text, rpc_id)
        if result is None:
            raise RuntimeError(f"No result found for RPC {rpc_id}. Response may indicate expired session or updated RPC ID.")
        return result
