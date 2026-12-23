"""Build a CUDA-compatible view of the pinned E5 graph, without requantizing it."""

from pathlib import Path

import numpy as np
import onnx
from onnx import TensorProto, helper, numpy_helper

from .checkpoints import E5, E5_CUDA, verify, verify_cuda


def convert(model):
    """Keep the original quantizers and scales. Move exact integer dot products to CUDA."""
    graph = model.graph
    constants = {item.name: item for item in graph.initializer}
    centered = {}
    products = set()
    nodes = []

    def op(kind, *inputs, output=None, **attrs):
        name = f"e5_cuda_{len(nodes)}_{kind}"
        output = output or name
        nodes.append(helper.make_node(kind, inputs, [output], name=name, **attrs))
        return output

    for node in graph.node:
        if node.op_type == "DynamicQuantizeLinear":
            nodes.append(node)
            value, _, zero = node.output
            centered[value, zero] = op(
                "Sub",
                op("Cast", value, to=TensorProto.FLOAT),
                op("Cast", zero, to=TensorProto.FLOAT),
            )
        elif node.op_type == "MatMulInteger":
            a, b, az, bz = node.input
            left = centered[a, az]
            output = node.output[0]
            products.add(output)
            if b in constants:
                # For every partial sum, |sum((q-z)*w)| <= 255 * sum(abs(w)).
                # FP32 represents all integers through 2**24 exactly, irrespective of order.
                weights = numpy_helper.to_array(constants[b]).astype(np.int64)
                if np.any(numpy_helper.to_array(constants[bz])) or (
                    255 * np.abs(weights).sum(axis=0).max() > 2**24
                ):
                    raise ValueError("E5 projection exceeds exact FP32 range")
                constants[b] = numpy_helper.from_array(weights.astype(np.float32), name=b)
                op("MatMul", left, b, output=output)
            else:
                # Attention multiplies two dynamic inputs. Its reduction can span
                # the full sequence (384 * 255**2 > 2**24). Round only at the
                # original int32 -> float boundary, including on long documents.
                right = centered[b, bz]
                dot = op(
                    "MatMul",
                    op("Cast", left, to=TensorProto.DOUBLE),
                    op("Cast", right, to=TensorProto.DOUBLE),
                )
                op("Cast", dot, to=TensorProto.FLOAT, output=output)
        elif node.op_type == "Cast" and node.input[0] in products:
            if helper.get_attribute_value(node.attribute[0]) != TensorProto.FLOAT:
                raise ValueError("Unexpected E5 output type")
            op("Identity", node.input[0], output=node.output[0])
        else:
            nodes.append(node)

    if len(products) != 96:
        raise ValueError("Unexpected E5 projection count")
    used = {name for node in nodes for name in node.input}
    del graph.value_info[:]
    del graph.node[:]
    graph.node.extend(nodes)
    del graph.initializer[:]
    graph.initializer.extend(value for key, value in constants.items() if key in used)
    onnx.checker.check_model(model)
    return model


def build(checkpoint):
    verify(checkpoint, E5)
    original = onnx.load(checkpoint / "model_qint8_avx512_vnni.onnx")
    onnx.save(convert(original), checkpoint / E5_CUDA)
    verify_cuda(checkpoint)


if __name__ == "__main__":
    build(Path("/opt/models") / E5)
