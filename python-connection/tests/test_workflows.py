"""Regression coverage for the connection picker and new-profile defaults."""
import asyncio
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import profiles
import routing
import subscriptions
import runner


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.enterContext(patch.object(profiles, "ROOT", Path(root.name)))
        self.node = {"type": "ss", "server": "127.0.0.1", "port": 9, "cipher": "aes-128-gcm",
                     "password": "fixture-only", "name": "First"}
        self.source = subscriptions.import_source("Fixture", text=json.dumps([self.node]))["id"]
        self.node_id = subscriptions.view()[0]["nodes"][0]["id"]

    def test_browse_and_test_do_not_create_or_apply_profiles(self):
        subscriptions.candidate(self.source, self.node_id)
        self.assertEqual(profiles.list_profiles(), [])
        self.assertEqual(profiles.current_profile(), "")

    def test_rotation_requires_explicit_apply_and_never_exposes_credentials(self):
        ident = subscriptions.select(self.source, self.node_id)["id"]
        profiles.use(ident)
        changed = dict(self.node, password="rotated-fixture")
        subscriptions.import_source("Fixture", text=json.dumps([changed]), ident=self.source)
        view = subscriptions.view()
        self.assertTrue(view[0]["nodes"][0]["needs_apply"])
        self.assertNotIn("rotated-fixture", json.dumps(view))
        self.assertEqual(profiles.load(ident)[1]["node"], self.node)
        subscriptions.select(self.source, self.node_id)
        self.assertFalse(subscriptions.view()[0]["nodes"][0]["needs_apply"])
        self.assertEqual(profiles.load(ident)[1]["node"], changed)

    def test_cloud_fields_belong_to_configuration_and_rules_to_rules_page(self):
        from html.parser import HTMLParser

        class Panels(HTMLParser):
            def __init__(self):
                super().__init__()
                self.stack = []
                self.owners = {}

            def handle_starttag(self, tag, attrs):
                ident = dict(attrs).get("id")
                if tag in ("section", "form"):
                    self.stack.append((tag, ident))
                if ident:
                    self.owners[ident] = {item for _, item in self.stack}

            def handle_endtag(self, tag):
                if tag in ("section", "form"):
                    self.stack.pop()

        panels = Panels()
        panels.feed(Path(profiles.__file__).with_name("web").joinpath("index.html").read_text())
        for field in ("name", "server_ip", "server_port", "server_name", "username", "password", "cloud_save", "cloud_cancel"):
            self.assertEqual(panels.owners[field], {"connections", "cloud_form"})
        for control in ("add_rule", "china_enabled", "rule_list", "rule_form"):
            self.assertIn("rules", panels.owners[control])
        for control in ("node_filter", "nodes", "test", "cancel_test", "edit", "profiles", "new", "subscriptions", "replace_subscription"):
            self.assertIn("connections", panels.owners[control])
            self.assertNotIn("apps", panels.owners[control])
        for control in ("global_toggle", "copy_cmd"):
            self.assertIn("apps", panels.owners[control])

    def test_shared_direct_list_across_cloud_and_node(self):
        profiles.atomic_json(profiles.ROOT / ".company-dns.json",
                             {"domains": ["*.bank.test"], "servers": ["10.1.1.25"]})
        node, creds, base = subscriptions.candidate(self.source, self.node_id)[1]
        cloud = dict(name="cloud", interface="", server_ip="127.0.0.1", server_port=443,
                     server_name="localhost", default="proxy", direct=["legacy.test"])
        profiles.save("cloud", cloud, {"username": "test", "password": "fixture"})
        first = profiles.direct_view()
        self.assertIn("legacy.test", first["entries"])
        def edit(op, **args):
            return profiles.edit_direct(dict(op=op, revision=profiles.direct_view()["revision"], **args))
        edit("add", value="My.Example.")
        with self.assertRaises(ValueError):
            profiles.edit_direct(dict(op="china", enabled=False, revision=first["revision"]))
        def route(cfg, host):
            router = routing.Router(profiles.runtime_rules(cfg), base, lambda *_: "203.0.113.71")
            return asyncio.run(router.resolve_route(host))[0]
        for cfg in [cloud, node]:
            self.assertEqual(route(cfg, "my.example"), "direct")
            self.assertEqual(route(cfg, "1.0.1.1"), "direct")
            with patch.object(routing, "query_private_dns", return_value=("10.0.1.1", 10)) as dns:
                self.assertEqual(route(cfg, "a.bank.test"), "direct")
                dns.assert_called_once_with("a.bank.test", "10.1.1.25")
        edit("remove", value="my.example")
        edit("china", enabled=False)
        for cfg in [cloud, node]:
            self.assertEqual(route(cfg, "my.example"), "proxy")
            self.assertEqual(route(cfg, "1.0.1.1"), "proxy")
        self.assertNotIn("my.example", profiles.direct_view()["entries"])

    def test_cn_suffix_covers_bigmodel_without_a_dedicated_preset(self):
        self.assertNotIn("*.bigmodel.cn", profiles.default_rules()["direct"])
        old = profiles.initial_direct_policy()
        old["entries"].append("*.bigmodel.cn")
        profiles.atomic_json(profiles.ROOT / ".direct-list.json", old)
        self.assertNotIn("*.bigmodel.cn", profiles.direct_view()["entries"])
        effective = profiles.runtime_rules({"interface": ""})
        effective["china_routing"]["enabled"] = False
        router = routing.Router(effective, profiles.ROOT, lambda *_: "203.0.113.9")
        for host in ("bigmodel.cn", "open.bigmodel.cn"):
            self.assertEqual(asyncio.run(router.resolve_route(host))[0], "direct")
        profiles.edit_direct(dict(op="add", value="*.bigmodel.cn", revision=profiles.direct_view()["revision"]))
        self.assertIn("*.bigmodel.cn", profiles.direct_view()["entries"])

    def test_rename_keeps_subscription_credentials_and_nodes(self):
        before = subscriptions.catalog()["sources"][self.source]
        subscriptions.rename_source(self.source, "New")
        self.assertEqual(subscriptions.catalog()["sources"][self.source], dict(before, name="New"))

    def test_switch_keeps_fixed_project_and_changes_next_follow_launch(self):
        spec = importlib.util.spec_from_file_location("connection_cli", Path(profiles.__file__).with_name("ai-connection.py"))
        cli = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cli)
        first = subscriptions.select(self.source, self.node_id)["id"]
        profiles.use(first)
        def launch(ref):
            with patch.object(sys, "argv", ["tool", "--profile", ref, "run", "--", "codex"]), patch.object(runner, "run", return_value=0) as run:
                cli.main()
                return run.call_args.args[0]
        follow = profiles.follow_id()
        self.assertEqual(launch(follow), first)
        second = dict(self.node, name="Second")
        subscriptions.import_source("Fixture", text=json.dumps([second]), ident=self.source)
        self.assertEqual(profiles.current_profile(), first)
        chosen = subscriptions.select(self.source, subscriptions.view()[0]["nodes"][0]["id"])["id"]
        profiles.use(chosen)
        self.assertEqual(launch(follow), chosen)
        self.assertEqual(launch(first), first)
        subscriptions.remove_source(self.source)
        self.assertEqual(profiles.load(chosen)[1]["node"]["name"], "Second")

    def test_private_defaults_resolve_company_only_at_its_dns(self):
        policy = {"domains": ["*.corp.test"], "servers": ["10.0.0.53"]}
        profiles.atomic_json(profiles.ROOT / ".company-dns.json", policy)
        ident, (config, _, base) = subscriptions.candidate(self.source, self.node_id)
        config["interface"] = ""
        router = routing.Router(config, base, lambda *_: "203.0.113.7")
        route = lambda host: asyncio.run(router.resolve_route(host))[0]
        self.assertEqual(route("192.168.1.10"), "direct")
        self.assertEqual(route("example.cn"), "direct")
        self.assertEqual(route("www.baidu.com"), "direct")
        self.assertEqual(route("1.0.1.1"), "direct")
        self.assertEqual(route("example.invalid"), "proxy")
        with patch.object(routing, "query_private_dns", return_value=("10.0.0.3", 30)) as lookup:
            self.assertEqual(route("wiki.corp.test"), "direct")
            lookup.assert_called_once_with("wiki.corp.test", "10.0.0.53")
        with patch.object(routing, "query_private_dns", side_effect=OSError()):
            with self.assertRaises(OSError): route("missing.corp.test")
        self.assertEqual(config["proxy"], [])

    def test_switch_subscription_remembers_and_pending_fails_closed(self):
        self.assertEqual(subscriptions.choose_source(self.source)["id"], "")
        self.assertEqual(profiles.current_profile(), "")
        first = subscriptions.select(self.source, self.node_id)["id"]
        profiles.use(first)
        second = subscriptions.import_source("B", text=json.dumps([dict(self.node, name="Second")]))["id"]
        subscriptions.choose_source(second)
        self.assertEqual(profiles.current_profile(), "")
        self.assertEqual(subscriptions.choose_source(self.source)["id"], first)

    def test_global_blocks_cover_cloud_node_and_all_mode(self):
        from relay import Relay
        profiles.set_blocks(["*.example.test"], [])
        with self.assertRaises(ValueError): profiles.set_blocks([], [])
        configs = [subscriptions.candidate(self.source, self.node_id)[1]]
        configs.append(({"interface": "", "default": "proxy", "direct": ["*.example.test"]},
                        {"username": "demo", "password": "demo"}, profiles.ROOT))
        for config, creds, base in configs:
            for mode in ("proxy_all", "rules"):
                relay = Relay(dict(config, routing_mode=mode), creds, base)
                self.assertEqual(asyncio.run(relay.router.resolve_route("test.example.test")), ("block", None))
        self.assertNotIn("block", configs[1][0])

    def test_commands_quote_paths_and_keep_cli_permissions_explicit(self):
        import base64, shlex, launch_commands
        data = {"cli": "claude", "shell": "shell", "directory": "/tmp/中文 O'Neil", "bypass": True}
        args = shlex.split(launch_commands.build(data, "chosen", "/a b/python", "/a b/tool.py", False))
        self.assertEqual(args, ["/a b/python", "/a b/tool.py", "--profile", "chosen", "--cwd", data["directory"],
                                "run", "--", "claude", "--dangerously-skip-permissions"])
        data.update(cli="codex", shell="powershell", directory="C:/A B/O'Neil", bypass=False)
        ps = launch_commands.build(data, "ref", "C:/Python/python.exe", "C:/工具/tool.py", True)
        self.assertIn("'C:/A B/O''Neil'", ps)
        self.assertNotIn("bypass", ps)
        data.update(shell="cmd", directory="C:/%USER%/project", bypass=True)
        cmd = launch_commands.build(data, "ref", "C:/Python/python.exe", "C:/工具/tool.py", True)
        decoded = base64.b64decode(cmd.split()[-1]).decode("utf-16le")
        self.assertIn("'--dangerously-bypass-approvals-and-sandbox'", decoded)
        self.assertIn("'C:/%USER%/project'", decoded)

    def test_latency_probe_overrides_direct_without_bypassing_blocks(self):
        import latency
        config = {"default": "direct", "direct": [latency.HOST]}
        probe = latency.force_probe_route(config)
        self.assertNotIn("proxy", config)
        self.assertEqual(asyncio.run(routing.Router(probe, profiles.ROOT, None).resolve_route(latency.HOST)), ("proxy", None))
        probe["block"] = [latency.HOST]
        self.assertEqual(asyncio.run(routing.Router(probe, profiles.ROOT, None).resolve_route(latency.HOST)), ("block", None))
