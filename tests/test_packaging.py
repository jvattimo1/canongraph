def test_backends_subpackage_is_discoverable():
    from setuptools import find_packages
    pkgs = find_packages(include=["canongraph*"])
    assert "canongraph" in pkgs, pkgs
    assert "canongraph.backends" in pkgs, pkgs
