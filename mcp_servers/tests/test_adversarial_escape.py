import pytest
from sandboxes.docker_gvisor_driver import HardenedSandbox


@pytest.mark.asyncio
async def test_normal_python_execution():
    box = HardenedSandbox(timeout_sec=5)
    res = await box.run_python("print(sum(range(1, 11)))")
    assert res.exit_code == 0
    assert res.timed_out is False
    assert res.stdout.strip() == "55"


@pytest.mark.asyncio
async def test_blocks_network_access():
    box = HardenedSandbox(timeout_sec=5)
    code = "import urllib.request; urllib.request.urlopen('https://example.com', timeout=2)"
    res = await box.run_python(code)
    assert res.exit_code != 0


@pytest.mark.asyncio
async def test_blocks_writing_to_root_filesystem():
    box = HardenedSandbox(timeout_sec=5)
    code = "with open('/hacked.txt', 'w') as f: f.write('nope')"
    res = await box.run_python(code)
    assert res.exit_code != 0


@pytest.mark.asyncio
async def test_kills_infinite_loop_on_timeout():
    box = HardenedSandbox(timeout_sec=2)
    res = await box.run_python("while True: pass")
    assert res.timed_out is True
    assert res.exit_code == 124