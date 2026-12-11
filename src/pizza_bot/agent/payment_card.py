"""Keep a supplied card in process memory, outside agent messages and checkpoints."""

from __future__ import annotations

import re


CARD_CANDIDATE = re.compile(r"(?<!\d)\d(?:[\d -]{11,25})\d(?!\d)")


def valid_card_number(value: str) -> bool:
    digits = re.sub(r"[ -]", "", value)
    if not digits.isdigit() or not 13 <= len(digits) <= 19:
        return False
    total = 0
    for index, character in enumerate(reversed(digits)):
        digit = int(character)
        if index % 2:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return total % 10 == 0


def remove_card_from_message(message: str) -> tuple[str, str | None]:
    """Return a safe agent message and the latest valid card, if supplied."""
    card = None

    def replace(match: re.Match[str]) -> str:
        nonlocal card
        candidate = match.group()
        if valid_card_number(candidate):
            card = re.sub(r"[ -]", "", candidate)
            return "[CARD_RECEIVED_IN_SESSION]"
        return "[INVALID_CARD_NUMBER]"

    return CARD_CANDIDATE.sub(replace, message), card
