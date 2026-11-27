
from cosigner.models import CosignerBaseModel


def test_cosigner_base_model_can_be_created():
    model = CosignerBaseModel()

    assert isinstance(model, CosignerBaseModel)
