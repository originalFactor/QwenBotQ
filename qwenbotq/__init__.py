# Copyright (c) 2026 originalFactor
#
# This software is released under the MIT License.
# https://opensource.org/licenses/MIT

"""Importable package and NoneBot entry point.

NoneBot injects ``__plugin__`` before executing a plugin module. Ordinary imports
of the domain/core modules must not initialize a bot or read deployment settings.
"""

if "__plugin__" in globals():
    import truststore

    truststore.inject_into_ssl()

    from .bootstrap import setup

    setup()
