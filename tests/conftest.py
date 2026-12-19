import pytest

from prot_cplx.app import create_app
from prot_cplx.config import load_config


@pytest.fixture
def config(tmp_path):
    return load_config(workspace=tmp_path / 'workspace', worker=False)


@pytest.fixture
def client(config):
    return create_app(config).test_client()
