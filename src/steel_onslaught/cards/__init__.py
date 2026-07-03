"""Card system — contracts, seeded dealer, and registries (Phase 1).

Everything is CONTRACT + NODE + HANDLER: cards/decks are data contracts
(``steel_onslaught.contracts.card`` / ``.deck``), the dealer is a pure COMPUTE
node (``DealerCompute``), and every card state transition is a first-class
``SOEventType`` event folded into the append-only ledger. No card engine, no
manager, no hidden state.
"""

from __future__ import annotations
