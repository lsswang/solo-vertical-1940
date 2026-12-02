"""Domain errors for the joint-printing quota exercise."""
from __future__ import annotations


class QuotaError(Exception):
    """Base class for all domain violations."""


class UnknownMember(QuotaError):
    pass


class UnknownProcess(QuotaError):
    pass


class UnknownContribution(QuotaError):
    pass


class UnknownBench(QuotaError):
    pass


class UnknownOrder(QuotaError):
    pass


class DuplicateContribution(QuotaError):
    pass


class DuplicateBench(QuotaError):
    pass


class DuplicateOrder(QuotaError):
    pass


class InvalidAmount(QuotaError):
    pass


class InvalidKind(QuotaError):
    pass


class InvalidTransition(QuotaError):
    pass


class NotPermittedGuarantor(QuotaError):
    pass


class OverRefund(QuotaError):
    pass


class InsufficientBalance(QuotaError):
    pass


class InsufficientAllocation(QuotaError):
    """The bench's own named allocation cannot cover the request yet."""


class AccountingOffline(QuotaError):
    """The accounting seat is disconnected; contracts must wait for recovery."""


class UnauthorizedReturn(QuotaError):
    pass


class StaleEntry(QuotaError):
    """A re-delivered receipt that does not match the original ledger."""


class JournalGap(QuotaError):
    """An append-only receipt skipped a sequence number."""
