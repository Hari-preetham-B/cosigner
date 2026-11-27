
"""
Cosigner data models.

This module will contain the validated data contracts
used by the bill management agent.
"""

from pydantic import BaseModel


class CosignerBaseModel(BaseModel):
    """
    Base class for Cosigner's validated data models.

    Shared validation configuration will be added here
    after the architecture is finalised.
    """

    pass
