#  Copyright 2023 Adobe. All rights reserved.
#  This file is licensed to you under the Apache License, Version 2.0 (the "License");
#  you may not use this file except in compliance with the License. You may obtain a copy
#  of the License at http://www.apache.org/licenses/LICENSE-2.0
#
#  Unless required by applicable law or agreed to in writing, software distributed under
#  the License is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR REPRESENTATIONS
#  OF ANY KIND, either express or implied. See the License for the specific language
#  governing permissions and limitations under the License.

"""Clients built from the same config reuse one IMS token."""

import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

import aepp
from aepp import catalog, datasets, flowservice


class TokenSharingTest(unittest.TestCase):
    def setUp(self):
        self.token_calls = []

        def fake_post(url, *args, **kwargs):
            self.token_calls.append(url)
            response = mock.Mock()
            response.json.return_value = {
                "access_token": f"tok{len(self.token_calls)}",
                "expires_in": 86400,
            }
            return response

        self.fake_post = fake_post
        patcher = mock.patch("aepp.connector.requests.post", fake_post)
        patcher.start()
        self.addCleanup(patcher.stop)

    @staticmethod
    def _configure(**kwargs):
        return aepp.configure(
            org_id="example@AdobeOrg",
            client_id="cid",
            secret="sec",
            scopes="a,b",
            sandbox="sbx",
            **kwargs,
        )

    def test_clients_reuse_token_with_connect_object(self):
        cfg = self._configure(connectInstance=True)
        for cls in (datasets.DataSets, catalog.Catalog, flowservice.FlowService):
            cls(config=cfg)
        self.assertEqual(len(self.token_calls), 1)

    def test_connect_token_is_reused_by_clients(self):
        cfg = self._configure(connectInstance=True)
        cfg.connect()
        datasets.DataSets(config=cfg)
        catalog.Catalog(config=cfg)
        self.assertEqual(len(self.token_calls), 1)
        self.assertEqual(cfg.getConfigObject()["token"], cfg.token)

    def test_clients_reuse_token_with_global_config(self):
        self._configure()
        datasets.DataSets()
        catalog.Catalog()
        flowservice.FlowService()
        self.assertEqual(len(self.token_calls), 1)

    def test_expired_token_is_refreshed_once_and_shared(self):
        cfg = self._configure(connectInstance=True)
        datasets.DataSets(config=cfg)
        cfg.getConfigObject()["date_limit"] = 0  # force expiry
        catalog.Catalog(config=cfg)
        catalog.Catalog(config=cfg)
        self.assertEqual(len(self.token_calls), 2)

    def test_concurrent_clients_make_one_login(self):
        cfg = self._configure(connectInstance=True)

        def slow_post(*args, **kwargs):
            time.sleep(0.05)  # widen the race window
            return self.fake_post(*args, **kwargs)

        with mock.patch("aepp.connector.requests.post", slow_post):
            with ThreadPoolExecutor(max_workers=20) as pool:
                list(pool.map(lambda _: catalog.Catalog(config=cfg), range(20)))
        self.assertEqual(len(self.token_calls), 1)

    def test_concurrent_refresh_makes_one_login(self):
        cfg = self._configure(connectInstance=True)
        clients = [catalog.Catalog(config=cfg) for _ in range(10)]
        self.assertEqual(len(self.token_calls), 1)
        cfg.getConfigObject()["date_limit"] = 0
        for client in clients:
            client.connector.config["date_limit"] = 0
        with ThreadPoolExecutor(max_workers=10) as pool:
            list(pool.map(lambda c: c.connector._checkingDate(), clients))
        self.assertEqual(len(self.token_calls), 2)


if __name__ == "__main__":
    unittest.main()
