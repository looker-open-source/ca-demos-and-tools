# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#      http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Opening and closing the transports GeminiDataAnalyticsClient holds.

A channel is expensive and nothing released one. discover_gcp_agents builds a
client per configured location on every Discover click, and a resource outside
the client's own location used to get a transport built fresh and dropped on
every call, so the channels and their thread pools piled up in the gunicorn
worker until Cloud Run killed the container. The cache and close() are the fix,
and nothing referenced either of them.

The cache is read from several threads at once. gunicorn serves Dash with
--threads 8, so two requests for the same region can both miss it.
"""

import logging
import threading
import time
from unittest import mock

from google.cloud import geminidataanalytics_v1beta as gda
from google.cloud.geminidataanalytics_v1beta.services.data_agent_service.transports import base as data_agent_transport
from google.cloud.geminidataanalytics_v1beta.services.data_chat_service.transports import base as data_chat_transport
from prism.server.clients.gemini_data_analytics_client import GeminiDataAnalyticsClient
import pytest

_PROJECT = "projects/test-project/locations/us-central1"


def _make_agent_client() -> mock.MagicMock:
  """An autospecced DataAgentServiceClient with an autospecced transport."""
  service_client = mock.create_autospec(
      gda.DataAgentServiceClient, instance=True
  )
  service_client.transport = mock.create_autospec(
      data_agent_transport.DataAgentServiceTransport, instance=True
  )
  return service_client


def _make_chat_client() -> mock.MagicMock:
  """An autospecced DataChatServiceClient with an autospecced transport."""
  service_client = mock.create_autospec(
      gda.DataChatServiceClient, instance=True
  )
  service_client.transport = mock.create_autospec(
      data_chat_transport.DataChatServiceTransport, instance=True
  )
  return service_client


@pytest.fixture(name="client")
def _client():
  """A client whose constructor never looks for credentials."""
  with mock.patch("google.auth.default", return_value=(None, "test-project")):
    yield GeminiDataAnalyticsClient(project=_PROJECT)


def test_one_transport_per_location_and_only_one(client):
  """Two locations are two cached clients, and the same location is reused."""
  with mock.patch.object(
      GeminiDataAnalyticsClient,
      "_create_agent_client",
      side_effect=lambda location: _make_agent_client(),
  ) as create:
    europe = client._transport_for_location("agent", "europe-west1")  # pylint: disable=protected-access
    europe_again = client._transport_for_location("agent", "europe-west1")  # pylint: disable=protected-access
    asia = client._transport_for_location("agent", "asia-east1")  # pylint: disable=protected-access

  assert europe_again is europe, "the second call built a second channel"
  assert asia is not europe
  assert create.call_count == 2


def test_the_two_kinds_do_not_share_a_cache_entry(client):
  """A chat client and an agent client are different objects.

  They are keyed on (kind, location), so a chat call after an agent call to the
  same region must not be answered with the agent client.
  """
  with (
      mock.patch.object(
          GeminiDataAnalyticsClient,
          "_create_agent_client",
          side_effect=lambda location: _make_agent_client(),
      ),
      mock.patch.object(
          GeminiDataAnalyticsClient,
          "_create_chat_client",
          side_effect=lambda location: _make_chat_client(),
      ),
  ):
    agent = client._transport_for_location("agent", "europe-west1")  # pylint: disable=protected-access
    chat = client._transport_for_location("chat", "europe-west1")  # pylint: disable=protected-access

  assert agent is not chat


def test_two_threads_missing_the_same_location_open_one_transport(client):
  """Both used to build one, and the second overwrote the first in the dict.

  Nothing then held a reference to the first, so it could never be closed:
  the same leak the cache was added to stop, one per race instead of one per
  call.
  """
  built = []

  def _slow_create(location):
    del location
    # Wide enough that every thread is inside the miss window at once.
    time.sleep(0.05)
    service_client = _make_agent_client()
    built.append(service_client)
    return service_client

  got = []

  def _ask():
    got.append(
        client._transport_for_location("agent", "europe-west1")  # pylint: disable=protected-access
    )

  with mock.patch.object(
      GeminiDataAnalyticsClient,
      "_create_agent_client",
      side_effect=_slow_create,
  ):
    threads = [threading.Thread(target=_ask) for _ in range(8)]
    for thread in threads:
      thread.start()
    for thread in threads:
      thread.join(timeout=30)

  assert len(built) == 1, "a second thread opened a channel nothing can close"
  assert len(got) == 8
  assert all(service_client is built[0] for service_client in got)


def test_close_closes_every_transport_the_client_opened(client, caplog):
  """The two for its own location, and every cached one beside them."""
  own_chat = _make_chat_client()
  own_agent = _make_agent_client()
  client.chat_client = own_chat
  client.agent_client = own_agent

  regional_chat = _make_chat_client()
  regional_agent = _make_agent_client()
  with (
      mock.patch.object(
          GeminiDataAnalyticsClient,
          "_create_chat_client",
          return_value=regional_chat,
      ),
      mock.patch.object(
          GeminiDataAnalyticsClient,
          "_create_agent_client",
          return_value=regional_agent,
      ),
  ):
    client._transport_for_location("chat", "europe-west1")  # pylint: disable=protected-access
    client._transport_for_location("agent", "asia-east1")  # pylint: disable=protected-access

  with caplog.at_level(logging.WARNING):
    client.close()

  own_chat.transport.close.assert_called_once()
  own_agent.transport.close.assert_called_once()
  regional_chat.transport.close.assert_called_once()
  regional_agent.transport.close.assert_called_once()
  assert not caplog.records


def test_close_releases_real_gapic_clients_without_warning(client, caplog):
  """Real GAPIC clients close via client.transport.close(), not client.close()."""
  # DataAgentServiceClient and DataChatServiceClient expose close() on their
  # underlying transport (matching their own __exit__ implementations), not on
  # the client object itself.
  agent_transport = mock.create_autospec(
      data_agent_transport.DataAgentServiceTransport, instance=True
  )
  agent_transport.host = "localhost"
  chat_transport = mock.create_autospec(
      data_chat_transport.DataChatServiceTransport, instance=True
  )
  chat_transport.host = "localhost"
  regional_transport = mock.create_autospec(
      data_agent_transport.DataAgentServiceTransport, instance=True
  )
  regional_transport.host = "localhost"

  client.agent_client = gda.DataAgentServiceClient(transport=agent_transport)
  client.chat_client = gda.DataChatServiceClient(transport=chat_transport)
  with mock.patch.object(
      GeminiDataAnalyticsClient,
      "_create_agent_client",
      return_value=gda.DataAgentServiceClient(transport=regional_transport),
  ):
    client._transport_for_location("agent", "europe-west1")  # pylint: disable=protected-access

  with caplog.at_level(logging.WARNING):
    client.close()

  agent_transport.close.assert_called_once()
  chat_transport.close.assert_called_once()
  regional_transport.close.assert_called_once()
  assert not caplog.records


def test_close_forgets_the_transports_it_closed(client, caplog):
  """Calling it twice must not close a channel that is already gone."""
  agent_client = _make_agent_client()
  client.agent_client = agent_client

  with caplog.at_level(logging.WARNING):
    client.close()
    client.close()

  agent_client.transport.close.assert_called_once()
  assert not caplog.records


def test_one_transport_refusing_to_close_does_not_keep_the_rest_open(client):
  """Otherwise the first raise leaks every channel behind it."""
  broken = _make_chat_client()
  broken.transport.close.side_effect = RuntimeError("channel already shut down")
  other = _make_agent_client()
  client.chat_client = broken
  client.agent_client = other

  client.close()

  other.transport.close.assert_called_once()


def test_the_context_manager_closes_on_the_way_out(client, caplog):
  """__exit__ is the only reason `with GeminiDataAnalyticsClient(...)` works."""
  agent_client = _make_agent_client()
  client.agent_client = agent_client

  with caplog.at_level(logging.WARNING):
    with client as entered:
      assert entered is client

  agent_client.transport.close.assert_called_once()
  assert not caplog.records


def test_chat_uses_global_endpoint_while_agent_uses_regional_endpoint():
  """Chat always uses the global endpoint; DataAgentService uses get_gda_endpoint."""
  with (
      mock.patch("google.auth.default", return_value=(None, "test-project")),
      mock.patch(
          "google.cloud.geminidataanalytics_v1beta.DataAgentServiceClient",
          autospec=True,
      ) as agent_cls,
      mock.patch(
          "google.cloud.geminidataanalytics_v1beta.DataChatServiceClient",
          autospec=True,
      ) as chat_cls,
  ):
    c_us = GeminiDataAnalyticsClient(
        project="projects/test-project/locations/us"
    )
    _ = c_us.agent_client
    _ = c_us.chat_client

    c_wildcard = GeminiDataAnalyticsClient(
        project="projects/test-project/locations/-"
    )
    _ = c_wildcard.agent_client

  assert agent_cls.call_count == 2
  us_call_kwargs = agent_cls.call_args_list[0].kwargs
  assert (
      us_call_kwargs["client_options"].api_endpoint
      == "geminidataanalytics.us.rep.googleapis.com"
  )
  assert us_call_kwargs["client_info"].user_agent == "PRISM"
  wildcard_call_kwargs = agent_cls.call_args_list[1].kwargs
  assert wildcard_call_kwargs["client_options"] is None
  assert wildcard_call_kwargs["client_info"].user_agent == "PRISM"
  chat_cls.assert_called_once()
  assert chat_cls.call_args.kwargs["client_info"].user_agent == "PRISM"


def test_regional_reads_use_global_wildcard_first_without_opening_regional(
    client,
):
  """Regional get_agent and list_agents query '-' on the global endpoint first."""
  agent_name = "projects/test-project/locations/us/dataAgents/agent-us"
  regional_client = _make_agent_client()
  candidate = mock.MagicMock()
  candidate.name = agent_name
  candidate.display_name = "US Agent"
  candidate.data_analytics_agent = None

  global_client = _make_agent_client()
  global_client.list_data_agents.return_value = [candidate]

  def _transport_for(kind, loc):
    assert kind == "agent"
    return regional_client if loc == "us" else global_client

  with mock.patch.object(
      client, "_transport_for_location", side_effect=_transport_for
  ):
    resolved = client.get_agent(agent_name)

  assert resolved is not None
  assert resolved.name == "US Agent"
  assert resolved.config.location == "us"
  assert resolved.config.agent_resource_id == "agent-us"
  global_client.list_data_agents.assert_called_once()
  regional_client.get_data_agent.assert_not_called()


def test_get_agent_falls_back_to_regional_when_global_wildcard_fails(client):
  """When '-' on the global endpoint fails, regional GetDataAgent recovers it."""
  agent_name = "projects/test-project/locations/us/dataAgents/agent-us"
  candidate = mock.MagicMock()
  candidate.name = agent_name
  candidate.display_name = "US Agent"
  candidate.data_analytics_agent = None

  regional_client = _make_agent_client()
  regional_client.get_data_agent.return_value = candidate

  global_client = _make_agent_client()
  global_client.list_data_agents.side_effect = RuntimeError(
      "wildcard list failed"
  )

  def _transport_for(kind, loc):
    assert kind == "agent"
    return regional_client if loc == "us" else global_client

  with mock.patch.object(
      client, "_transport_for_location", side_effect=_transport_for
  ):
    resolved = client.get_agent(agent_name)

  assert resolved is not None
  assert resolved.name == "US Agent"
  assert resolved.config.location == "us"
  assert resolved.config.agent_resource_id == "agent-us"
  regional_client.get_data_agent.assert_called_once()
