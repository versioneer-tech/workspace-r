# Copyright 2026, EOX (https://eox.at) and Versioneer (https://versioneer.at)
# SPDX-License-Identifier: Apache-2.0

# ruff: noqa: INP001, S101

import configparser
import json
import sys

files = json.load(sys.stdin)
keys = {"aws_access_key_id": "test-key", "aws_secret_access_key": "test-secret"}
for name, expected in {"bucket": keys, "session": {**keys, "aws_session_token": "test-session"}}.items():
    config = configparser.RawConfigParser()
    config.read_string(files[name]["data"])
    profile = config["default"]
    assert {key: value for key, value in profile.items() if key.startswith("aws_")} == expected
    service = config["services " + profile["services"]]
    s3 = configparser.RawConfigParser()
    s3.read_string(f"[service]\n{service['s3']}\n[profile]\n{profile['s3']}")
    assert s3["service"]["endpoint_url"] == "https://data.example.org"
    assert s3["profile"]["addressing_style"] == "path"
