"""Verify embedding failures through the admitted chat generation path."""
import unittest
from types import SimpleNamespace
from uuid import uuid4
from unittest.mock import patch

import test_f004_005_chat as fixtures
from ruvie.services.chat.service import ChatService
from ruvie.services.ai.embedding import EmbeddingUnavailableError


class EmbeddingRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ChatTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.service = ChatService(None, SimpleNamespace(), self.fixture.session_factory)

    def test_unconfigured_embedding_has_distinct_error_after_reply_policy(self):
        llm = fixtures.CapturingLlm()
        with patch('ruvie.services.ai.llm.LlmConnectionService.resolve_chat_adapter', return_value=llm), patch(
            'ruvie.services.ai.embedding.EmbeddingConnectionService.resolve_embedder',
            side_effect=EmbeddingUnavailableError('embedding_not_configured'),
        ):
            events = list(self.service.start('alpha', 'question', str(uuid4())))
        error = next(event for event in events if event.event == 'error')
        self.assertEqual(error.data['code'], 'embedding_unavailable')
        self.assertIsNone(llm.messages)
        self.assertFalse(any(event.event in {'delta', 'citations', 'completed'} for event in events))

    def test_reply_policy_failure_prevents_embedding_resolution(self):
        with patch('ruvie.services.ai.llm.LlmConnectionService.resolve_chat_adapter',
                   side_effect=ValueError('model_not_allowed')), patch(
            'ruvie.services.ai.embedding.EmbeddingConnectionService.resolve_embedder',
            side_effect=AssertionError('embedding must not run before reply policy'),
        ):
            with self.assertRaisesRegex(ValueError, 'model_not_allowed'):
                self.service.start('alpha', 'question', str(uuid4()))
