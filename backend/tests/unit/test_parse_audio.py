"""Audio and typed input use the same parser domain port."""

from unittest.mock import AsyncMock, Mock

import pytest

from app.application.use_cases.parse_transaction import ParseTransaction


@pytest.mark.asyncio
async def test_audio_uses_shared_parser_once() -> None:
    """ASR runs off the event loop; its transcript follows normal batch parsing."""
    parser = Mock(parse_many=AsyncMock(return_value=("draft",)))
    transcriber = Mock(transcribe=Mock(return_value="cơm 35k"))
    result = await ParseTransaction(parser).execute_audio(b"pcm", transcriber)
    assert result == ("draft",)
    transcriber.transcribe.assert_called_once_with(b"pcm", 16000)
    parser.parse_many.assert_awaited_once_with("cơm 35k")


@pytest.mark.asyncio
async def test_empty_transcript_never_reaches_classifier() -> None:
    """A failed transcription cannot produce a fabricated transaction."""
    parser = Mock()
    with pytest.raises(ValueError, match="1 to 2000"):
        await ParseTransaction(parser).execute_audio(
            b"pcm", Mock(transcribe=Mock(return_value=" "))
        )
    parser.parse_many.assert_not_called()


@pytest.mark.asyncio
async def test_empty_audio_never_reaches_transcriber() -> None:
    parser = Mock()
    transcriber = Mock()

    with pytest.raises(ValueError, match="Audio must not be empty"):
        await ParseTransaction(parser).execute_audio(b"", transcriber)

    transcriber.transcribe.assert_not_called()
    parser.parse_many.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("text", ["", " " * 2001])
async def test_invalid_typed_text_never_reaches_parser(text: str) -> None:
    parser = Mock()

    with pytest.raises(ValueError, match="1 to 2000"):
        await ParseTransaction(parser).execute_many(text)

    parser.parse_many.assert_not_called()


@pytest.mark.asyncio
async def test_typed_text_is_trimmed_before_parsing() -> None:
    parser = Mock(parse_many=AsyncMock(return_value=("draft",)))

    result = await ParseTransaction(parser).execute_many("  cơm 35k  ")

    assert result == ("draft",)
    parser.parse_many.assert_awaited_once_with("cơm 35k")
