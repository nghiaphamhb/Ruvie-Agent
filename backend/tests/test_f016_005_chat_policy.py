"""Failures resolving organization credentials must stop before embedding/context."""
import unittest
from unittest.mock import Mock, patch
from sqlalchemy.exc import SQLAlchemyError
from uuid import uuid4
import test_f004_005_chat as fixtures
from ruvie.services.chat.service import ChatService, ProviderUnavailableError
from ruvie.services.ai.llm import LlmStorageError, LlmNotConfiguredError
from ruvie.services.ai.secrets import LlmSecretError


class ChatSettingsFailureTests(unittest.TestCase):
    def test_storage_secret_and_unconfigured_errors_stop_before_embedding(self):
        fixture = fixtures.ChatTests()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        for error in (LlmSecretError(), LlmStorageError(), LlmNotConfiguredError(),
                      SQLAlchemyError('private-bound-parameters')):
            with self.subTest(error=type(error).__name__):
                embedder=Mock()
                service=ChatService(embedder,None,fixture.session_factory)
                with patch('ruvie.services.ai.llm.LlmConnectionService.resolve_chat_adapter',side_effect=error):
                    with self.assertRaises(ProviderUnavailableError):
                        service.start('alpha','question',str(uuid4()))
                embedder.embed_query.assert_not_called()
