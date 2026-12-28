"""合同与订单：只能查询。写入要以文件为依据、记版本与变更，由 V4 的导入流程完成（提案 Q1）。"""

from fastapi import APIRouter

from sales_ops.api.deps import SessionDep
from sales_ops.api.errors import problem_responses
from sales_ops.ledger import queries
from sales_ops.ledger.schemas import ContractDetail, OrderDetail

router = APIRouter(tags=["合同与订单"])


@router.get(
    "/contracts/{id}",
    summary="合同详情：表头、明细、批次、付款条款、版本与变更记录",
    responses=problem_responses("not_found", "validation_error"),
)
def get_contract(id: int, s: SessionDep) -> ContractDetail:
    return queries.get_contract(s, id)


@router.get(
    "/orders/{id}",
    summary="订单详情：明细、批次（含出运与交付事件）、付款节点（含请款与到账）、版本与变更记录",
    responses=problem_responses("not_found", "validation_error"),
)
def get_order(id: int, s: SessionDep) -> OrderDetail:
    return queries.get_order(s, id)
