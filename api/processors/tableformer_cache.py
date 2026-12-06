"""Make TableFormer's table decoder reuse work it already did.

TableFormer reads a table's structure one token at a time, up to 1024 tokens.
At every step its decoder (docling-ibm-models, transformer_rs.py) projects
the WHOLE sequence so far into attention keys and values, and projects the
whole page image (784 positions) again for cross-attention, even though only
one new token was added and the image never changes. So step n costs work in
proportion to n + 784, and a table of n tokens costs roughly n squared.

Measured 2026-12-05 on the Chinese IRS Publication 17 tax tables (pages
91-113, each about 50 rows by 20 columns): one page took 129s in isolation,
most of it in those projections, and the structure was then thrown away
because it hit the 1024-step limit. In the worker the whole document took
over three hours and starved the event loop (see executing_runs in
api/workers/worker.py).

This keeps each layer's projected keys and values between steps and only
projects the new token, and hands predict only the row it reads (see the end
of _decoder_forward for the memory that saves). The arithmetic is the same arithmetic; the tests in
api/tests/test_tableformer_cache.py check the decoded structures are
identical on real tables. The patch only applies to the decoder code it was
written against: if docling-ibm-models changes it, nothing is patched and a
warning says so.
"""
import hashlib
import inspect
import logging
import math
from typing import Optional

import torch
import torch.nn.functional as F

logger = logging.getLogger(__name__)

# sha256 of inspect.getsource(...) for the two forwards this replaces, in
# docling-ibm-models 4.0.5.
EXPECTED_DIGESTS = {
    "decoder": "2e8af2920299be503081006cd4c2bbdd976ec200adb3acf4afbebf0504521e42",
    "layer": "771872300b74970af3dc83f243c9f7faaa4f3710dff880e67327d0d531a2624d",
}

_applied = False


class _LayerState:
    __slots__ = ("k", "v", "n", "mem", "mem_k", "mem_v")

    def __init__(self):
        self.k = self.v = None
        self.n = 0
        self.mem = None
        self.mem_k = self.mem_v = None


def _split_heads(x, bsz, heads, head_dim):
    # (len, bsz, d) -> (bsz, heads, len, head_dim), as torch's MHA does.
    length = x.size(0)
    return x.contiguous().view(length, bsz * heads, head_dim).transpose(0, 1).view(bsz, heads, length, head_dim)


def _attend(mha, q, k, v):
    """torch.nn.MultiheadAttention's math with need_weights=False, no masks, eval."""
    tgt_len, bsz, d = q.shape
    heads = mha.num_heads
    head_dim = d // heads
    out = F.scaled_dot_product_attention(
        _split_heads(q, bsz, heads, head_dim),
        _split_heads(k, bsz, heads, head_dim),
        _split_heads(v, bsz, heads, head_dim),
    )
    out = out.permute(2, 0, 1, 3).contiguous().view(bsz * tgt_len, d)
    out = F.linear(out, mha.out_proj.weight, mha.out_proj.bias)
    return out.view(tgt_len, bsz, d)


def _layer_step(layer, tgt, memory, st: _LayerState):
    """TMTransformerDecoderLayer.forward, with the keys and values kept.

    The rows of `tgt` before st.n are the rows this layer saw last step,
    unchanged: the token embeddings for layer 0, and the previous layer's
    cached outputs for the rest (TMTransformerDecoder concatenates them).
    """
    sa = layer.self_attn
    wq, wk, wv = sa.in_proj_weight.chunk(3)
    bq, bk, bv = sa.in_proj_bias.chunk(3)
    new = tgt[st.n:]
    k_new = F.linear(new, wk, bk)
    v_new = F.linear(new, wv, bv)
    st.k = k_new if st.k is None else torch.cat([st.k, k_new], 0)
    st.v = v_new if st.v is None else torch.cat([st.v, v_new], 0)
    st.n = tgt.size(0)

    last = tgt[-1:]
    x = last + layer.dropout1(_attend(sa, F.linear(last, wq, bq), st.k, st.v))
    x = layer.norm1(x)

    if memory is not None:
        ca = layer.multihead_attn
        cwq, cwk, cwv = ca.in_proj_weight.chunk(3)
        cbq, cbk, cbv = ca.in_proj_bias.chunk(3)
        if st.mem is not memory:
            st.mem = memory
            st.mem_k = F.linear(memory, cwk, cbk)
            st.mem_v = F.linear(memory, cwv, cbv)
        x = x + layer.dropout2(_attend(ca, F.linear(x, cwq, cbq), st.mem_k, st.mem_v))
        x = layer.norm2(x)

    x = x + layer.dropout3(layer.linear2(layer.dropout(layer.activation(layer.linear1(x)))))
    return layer.norm3(x)


def _decoder_forward(self, tgt, memory=None, cache: Optional[torch.Tensor] = None,
                     memory_mask=None, tgt_key_padding_mask=None, memory_key_padding_mask=None):
    # Same contract as TMTransformerDecoder.forward. cache is None on the first
    # step of every table, which is where the kept keys and values start over.
    if self.training:
        return _ORIGINAL["decoder"](self, tgt, memory, cache, memory_mask,
                                    tgt_key_padding_mask, memory_key_padding_mask)
    if cache is None or getattr(self, "_kv_states", None) is None:
        self._kv_states = [_LayerState() for _ in self.layers]
    output = tgt
    tag_cache = []
    for i, mod in enumerate(self.layers):
        output = _layer_step(mod, output, memory, self._kv_states[i])
        tag_cache.append(output)
        if cache is not None and i + 1 < len(self.layers):
            output = torch.cat([cache[i], output], dim=0)
    if cache is not None:
        out_cache = torch.cat([cache, torch.stack(tag_cache, dim=0)], dim=1)
    else:
        out_cache = torch.stack(tag_cache, dim=0)
    # The original returns every row so far, (n, batch, d). predict only ever
    # reads decoded[-1], but it keeps that row in tag_H_buf for the box head,
    # and a row is a view that holds its whole tensor alive. Over 1024 steps
    # that kept every step's n x 512 output: about 2GB on Trane DC p15, whose
    # page then peaked at 3.1GB and was killed in a 4GB container
    # (2026-12-06). Returning only the last row gives predict the same values.
    return tag_cache[-1], out_cache


_ORIGINAL = {}


def _digest(fn) -> str:
    return hashlib.sha256(inspect.getsource(fn).encode()).hexdigest()


def source_digests():
    from docling_ibm_models.tableformer.models.table04_rs import transformer_rs as t
    # Digest the code that shipped, not this module's replacement once applied.
    return {
        "decoder": _digest(_ORIGINAL.get("decoder", t.TMTransformerDecoder.forward)),
        "layer": _digest(t.TMTransformerDecoderLayer.forward),
    }


def apply() -> bool:
    """Install the cached decoder. Returns whether it is in place."""
    global _applied
    if _applied:
        return True
    try:
        from docling_ibm_models.tableformer.models.table04_rs import transformer_rs as t
    except Exception:
        return False
    found = source_digests()
    if found != EXPECTED_DIGESTS:
        logger.warning(
            "TableFormer decoder code changed (docling-ibm-models upgrade?); "
            "not installing the cached decoder. Large tables will be slow. "
            "Re-check api/processors/tableformer_cache.py against the new code."
        )
        return False
    _ORIGINAL["decoder"] = t.TMTransformerDecoder.forward
    t.TMTransformerDecoder.forward = _decoder_forward
    _applied = True
    return True


def remove() -> None:
    """Put the original decoder back (tests compare the two)."""
    global _applied
    if not _applied:
        return
    from docling_ibm_models.tableformer.models.table04_rs import transformer_rs as t
    t.TMTransformerDecoder.forward = _ORIGINAL["decoder"]
    _applied = False
