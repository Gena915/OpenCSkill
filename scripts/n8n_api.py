#!/usr/bin/env python3
"""n8n API client for Clawdbot

Manages workflows, executions, and related operations via the n8n REST API.

This version is **stdlib-only** (no external Python dependencies).

Auth:
- Uses `X-N8N-API-KEY` header (set `N8N_API_KEY`)
- Base URL `N8N_BASE_URL` (e.g. https://n8n.example.com)
"""

from __future__ import annotations

import argparse
import json
import os
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional


class N8nClient:
    """n8n API client (stdlib-only)."""

    def __init__(self, base_url: str | None = None, api_key: str | None = None, timeout: int = 30):
        self.base_url = (base_url or os.getenv("N8N_BASE_URL") or "").rstrip("/")
        self.api_key = api_key or os.getenv("N8N_API_KEY")
        self.timeout = timeout

        if not self.base_url:
            raise ValueError("N8N_BASE_URL not found in environment")
        if not self.api_key:
            raise ValueError("N8N_API_KEY not found in environment")

        # Respect system trust store; allow overriding via env if needed.
        self._ssl_context = ssl.create_default_context()

        self._default_headers = {
            "X-N8N-API-KEY": self.api_key,
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    def _request(
        self,
        method: str,
        endpoint: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        json_body: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any] | List[Any]:
        """Make an API request to /api/v1/<endpoint>."""

        endpoint = endpoint.lstrip("/")
        url = f"{self.base_url}/api/v1/{endpoint}"
        if params:
            # Filter out Nones; stringify booleans to lowercase as n8n expects.
            clean = {}
            for k, v in params.items():
                if v is None:
                    continue
                if isinstance(v, bool):
                    clean[k] = str(v).lower()
                else:
                    clean[k] = str(v)
            qs = urllib.parse.urlencode(clean)
            if qs:
                url = f"{url}?{qs}"

        req_headers = dict(self._default_headers)
        if headers:
            req_headers.update(headers)

        data = None
        if json_body is not None:
            data = json.dumps(json_body).encode("utf-8")

        req = urllib.request.Request(url=url, data=data, method=method.upper(), headers=req_headers)

        try:
            with urllib.request.urlopen(req, timeout=self.timeout, context=self._ssl_context) as resp:
                raw = resp.read()
                if not raw:
                    return {}
                # n8n returns JSON
                return json.loads(raw.decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = ""
            try:
                body = e.read().decode("utf-8", errors="replace")
            except Exception:
                body = ""
            raise Exception(f"HTTP {e.code}: {body}") from e
        except urllib.error.URLError as e:
            raise Exception(f"Request failed: {e}") from e

    # Workflows
    def list_workflows(self, active: bool | None = None) -> List[Dict[str, Any]]:
        params = {}
        if active is not None:
            params["active"] = active
        return self._request("GET", "workflows", params=params)  # type: ignore[return-value]

    def get_workflow(self, workflow_id: str) -> Dict[str, Any]:
        return self._request("GET", f"workflows/{workflow_id}")  # type: ignore[return-value]

    def create_workflow(self, workflow_data: Dict[str, Any]) -> Dict[str, Any]:
        clean_data = dict(workflow_data)
        clean_data.pop("active", None)
        clean_data.pop("id", None)
        return self._request("POST", "workflows", json_body=clean_data)  # type: ignore[return-value]

    def update_workflow(self, workflow_id: str, workflow_data: Dict[str, Any]) -> Dict[str, Any]:
        return self._request("PATCH", f"workflows/{workflow_id}", json_body=workflow_data)  # type: ignore[return-value]

    def delete_workflow(self, workflow_id: str) -> Dict[str, Any]:
        return self._request("DELETE", f"workflows/{workflow_id}")  # type: ignore[return-value]

    def activate_workflow(self, workflow_id: str) -> Dict[str, Any]:
        return self._request("PATCH", f"workflows/{workflow_id}", json_body={"active": True})  # type: ignore[return-value]

    def deactivate_workflow(self, workflow_id: str) -> Dict[str, Any]:
        return self._request("PATCH", f"workflows/{workflow_id}", json_body={"active": False})  # type: ignore[return-value]

    # Executions
    def list_executions(self, workflow_id: str | None = None, limit: int = 20) -> List[Dict[str, Any]]:
        params: Dict[str, Any] = {"limit": limit}
        if workflow_id:
            params["workflowId"] = workflow_id
        return self._request("GET", "executions", params=params)  # type: ignore[return-value]

    def get_execution(self, execution_id: str) -> Dict[str, Any]:
        return self._request("GET", f"executions/{execution_id}")  # type: ignore[return-value]

    def delete_execution(self, execution_id: str) -> Dict[str, Any]:
        return self._request("DELETE", f"executions/{execution_id}")  # type: ignore[return-value]

    # Manual execution
    def execute_workflow(self, workflow_id: str, data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"workflowId": workflow_id}
        if data is not None:
            payload["data"] = data
        return self._request("POST", f"workflows/{workflow_id}/execute", json_body=payload)  # type: ignore[return-value]

    # Testing & Validation
    def validate_workflow(self, workflow_data: Dict[str, Any]) -> Dict[str, Any]:
        issues: Dict[str, Any] = {"errors": [], "warnings": [], "valid": True}

        if "nodes" not in workflow_data:
            issues["errors"].append("Missing 'nodes' field")
            issues["valid"] = False
            return issues

        nodes = workflow_data.get("nodes", [])
        connections = workflow_data.get("connections", {})

        node_names = set()
        for node in nodes:
            if "name" not in node:
                issues["errors"].append("Node missing 'name' field")
                issues["valid"] = False
            else:
                node_names.add(node["name"])

            if "type" not in node:
                issues["errors"].append(f"Node '{node.get('name', 'unknown')}' missing 'type' field")
                issues["valid"] = False

            if str(node.get("type", "")).startswith("n8n-nodes-base"):
                credentials = node.get("credentials", {})
                if not credentials and node.get("type") not in ["n8n-nodes-base.start", "n8n-nodes-base.set"]:
                    issues["warnings"].append(f"Node '{node.get('name')}' may require credentials")

        # Validate connections
        for source_node, targets in connections.items():
            if source_node not in node_names:
                issues["errors"].append(f"Connection references non-existent source node: {source_node}")
                issues["valid"] = False

            for output_connections in targets.values():
                for conn_list in output_connections:
                    for conn in conn_list:
                        target_node = conn.get("node")
                        if target_node and target_node not in node_names:
                            issues["errors"].append(f"Connection references non-existent target node: {target_node}")
                            issues["valid"] = False

        connected_nodes = set(connections.keys())
        for targets in connections.values():
            for output_connections in targets.values():
                for conn_list in output_connections:
                    for conn in conn_list:
                        connected_nodes.add(conn.get("node"))

        disconnected = node_names - connected_nodes
        if disconnected and len(nodes) > 1:
            for node in disconnected:
                issues["warnings"].append(f"Node '{node}' appears to be disconnected")

        return issues

    def dry_run_workflow(self, workflow_id: str, test_data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        result = self.execute_workflow(workflow_id, data=test_data)
        return {
            "execution_id": result.get("data", {}).get("executionId"),
            "status": "initiated",
            "test_data": test_data,
        }

    # Optimization & Analytics
    def get_workflow_statistics(self, workflow_id: str, days: int = 7) -> Dict[str, Any]:
        executions = self.list_executions(workflow_id=workflow_id, limit=100)

        stats: Dict[str, Any] = {
            "total_executions": len(executions),
            "successful": 0,
            "failed": 0,
            "execution_times": [],
            "error_patterns": {},
            "days": days,
        }

        for execution in executions:
            status = execution.get("finished")
            if status:
                stats["successful"] += 1
            else:
                stats["failed"] += 1
                error = (
                    execution.get("data", {})
                    .get("resultData", {})
                    .get("error", {})
                    .get("message", "Unknown error")
                )
                stats["error_patterns"].setdefault(error, 0)
                stats["error_patterns"][error] += 1

            exec_time = execution.get("stoppedAt")
            if exec_time:
                stats["execution_times"].append(exec_time)

        return stats


def _pretty_print(obj: Any):
    print(json.dumps(obj, indent=2, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description="n8n API client (stdlib-only)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("list-workflows")
    p.add_argument("--active", choices=["true", "false"], default=None)
    p.add_argument("--pretty", action="store_true")

    p = sub.add_parser("get-workflow")
    p.add_argument("--id", required=True)
    p.add_argument("--pretty", action="store_true")

    p = sub.add_parser("create")
    p.add_argument("--from-file", required=False)
    p.add_argument("--pretty", action="store_true")

    p = sub.add_parser("activate")
    p.add_argument("--id", required=True)

    p = sub.add_parser("deactivate")
    p.add_argument("--id", required=True)

    p = sub.add_parser("list-executions")
    p.add_argument("--id", required=False, help="workflow id")
    p.add_argument("--limit", type=int, default=10)
    p.add_argument("--pretty", action="store_true")

    p = sub.add_parser("get-execution")
    p.add_argument("--id", required=True)
    p.add_argument("--pretty", action="store_true")

    p = sub.add_parser("execute")
    p.add_argument("--id", required=True)
    p.add_argument("--data", required=False, help="JSON string")
    p.add_argument("--pretty", action="store_true")

    args = parser.parse_args()

    client = N8nClient()

    if args.cmd == "list-workflows":
        active = None
        if args.active is not None:
            active = args.active == "true"
        res = client.list_workflows(active=active)
        _pretty_print(res) if args.pretty else print(res)
        return

    if args.cmd == "get-workflow":
        res = client.get_workflow(args.id)
        _pretty_print(res) if args.pretty else print(res)
        return

    if args.cmd == "create":
        if not args.from_file:
            raise SystemExit("--from-file is required for create in this repo version")
        with open(args.from_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        res = client.create_workflow(data)
        _pretty_print(res) if args.pretty else print(res)
        return

    if args.cmd == "activate":
        print(client.activate_workflow(args.id))
        return

    if args.cmd == "deactivate":
        print(client.deactivate_workflow(args.id))
        return

    if args.cmd == "list-executions":
        res = client.list_executions(workflow_id=args.id, limit=args.limit)
        _pretty_print(res) if args.pretty else print(res)
        return

    if args.cmd == "get-execution":
        res = client.get_execution(args.id)
        _pretty_print(res) if args.pretty else print(res)
        return

    if args.cmd == "execute":
        payload = None
        if args.data:
            payload = json.loads(args.data)
        res = client.execute_workflow(args.id, data=payload)
        _pretty_print(res) if args.pretty else print(res)
        return


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
