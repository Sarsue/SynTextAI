"""The cached table decoder must decode exactly what the original decodes.

See api/processors/tableformer_cache.py. Real tables were compared end to end
on 2026-12-05 (the engineering overview has the numbers); these tests guard the
two things that can silently break later: the arithmetic, and a
docling-ibm-models upgrade changing the code the patch replaces.
"""
import pytest

torch = pytest.importorskip("torch")
transformer_rs = pytest.importorskip(
    "docling_ibm_models.tableformer.models.table04_rs.transformer_rs"
)

from api.processors import tableformer_cache as tc  # noqa: E402


def test_the_installed_decoder_is_the_one_the_patch_was_written_for():
    assert tc.source_digests() == tc.EXPECTED_DIGESTS, (
        "docling-ibm-models changed the TableFormer decoder; re-check "
        "tableformer_cache.py against it and update EXPECTED_DIGESTS"
    )


def _decode(decoder, embed, memory, steps):
    """The step loop of TableModel04_rs.predict, with fixed token choices."""
    outs, cache = [], None
    tags = embed[:1]
    for i in range(steps):
        decoded, cache = decoder(tags, memory, cache)
        outs.append(decoded[-1])
        tags = embed[: i + 2]
    return torch.stack(outs)


@pytest.mark.parametrize("steps", [1, 2, 40])
def test_cached_steps_match_the_original(steps):
    torch.manual_seed(0)
    d, heads, layers = 512, 4, 2
    decoder = transformer_rs.TMTransformerDecoder(
        transformer_rs.TMTransformerDecoderLayer(d_model=d, nhead=heads, dim_feedforward=1024),
        num_layers=layers,
    ).eval()
    embed = torch.randn(steps + 1, 1, d)
    memory = torch.randn(784, 1, d)

    with torch.no_grad():
        tc.remove()
        expected = _decode(decoder, embed, memory, steps)
        assert tc.apply()
        try:
            got = _decode(decoder, embed, memory, steps)
            # A second table on the same decoder must start clean.
            again = _decode(decoder, embed, memory, steps)
        finally:
            tc.remove()

    torch.testing.assert_close(got, expected, rtol=1e-5, atol=1e-5)
    torch.testing.assert_close(again, expected, rtol=1e-5, atol=1e-5)
