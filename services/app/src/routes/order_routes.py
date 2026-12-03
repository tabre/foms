"""Order routes: new order, warning fragment, orders list, complete, delete."""
from decimal import Decimal

from flask import Blueprint, flash, g, redirect, render_template, request

from src import errors as E
from src.controllers import order_controller
from src.formatting import fmt_amount
from src.models import Filament, Product
from src.routes import error_dict # Noqa: F401 (used by create path)

bp = Blueprint("order", __name__)


@bp.route("/orders/new")
def new_order():
    return render_template("new_order.html", form={}, errors={}, labels={})


def _order_labels(form):
    """Display names for the posted product, type, and filament, so the boxes
    still show what was chosen after a validation error."""
    product_id = str(form.get("product_id") or "").strip()
    filament_id = str(form.get("filament_id") or "").strip()
    product = g.db_session.get(Product, int(product_id)) if product_id.isdigit() else None
    filament = g.db_session.get(Filament, int(filament_id)) if filament_id.isdigit() else None
    return {
        "product": product.name if product else "",
        "type": (request.form.get("type") or "").strip(),
        "filament": filament.table_name if filament else "",
    }


@bp.route("/orders/new/warning")
def order_warning():
    product = g.db_session.get(Product, int(request.args.get("product_id") or 0))
    filament = g.db_session.get(Filament, int(request.args.get("filament_id") or 0))
    try:
        quantity = int(request.args.get("quantity") or 0)
    except ValueError:
        quantity = 0
    info = None
    if product and filament and quantity > 0:
        required = Decimal(quantity) * Decimal(product.weight_per_unit_g)
        available = Decimal(filament.weight_available_g)
        info = {
            "required": fmt_amount("filament", required),
            "available": fmt_amount("filament", available),
            "name": filament.table_name,
            "short": required > available,
        }
    return render_template("fragments/order_warning.html", info=info)


def _orders_context(error=None, message=None):
    ctx = order_controller.list_orders(
        g.db_session,
        open_page=int(request.args.get("open_page") or 1),
        done_page=int(request.args.get("done_page") or 1),
        search=request.values.get("q", ""),
    )
    ctx["error"] = error
    ctx["message"] = message
    return ctx


@bp.route("/orders/search")
def orders_search():
    return render_template("fragments/orders_region.html", **_orders_context())


@bp.route("/orders", methods=["GET", "POST"])
def orders():
    if request.method == "POST":
        cleaned, errs = order_controller.validate_create(request.form)
        if errs:
            return render_template("new_order.html", form=cleaned, errors=error_dict(errs),
                                   labels=_order_labels(cleaned))
        number, err = order_controller.create(g.db_session, cleaned)
        if err:
            return render_template("new_order.html", form=cleaned, errors={"Product": E.message(err)},
                                   labels=_order_labels(cleaned))
        flash(f"Order #{number} created.", "success")
        return redirect("/orders/new")
    return render_template("orders.html", **_orders_context())


@bp.route("/orders/<int:order_id>/complete", methods=["POST"])
def complete_order(order_id: int):
    order, err = order_controller.complete(g.db_session, order_id)
    if err:
        return render_template("fragments/orders_region.html", **_orders_context(E.message(err)))
    message = f"Order #{order.id} completed. {fmt_amount('filament', order.filament_required_g)} deducted from {order.filament.table_name}."
    return render_template("fragments/orders_region.html", **_orders_context(message=message))


@bp.route("/orders/<int:order_id>", methods=["DELETE"])
def delete_order(order_id: int):
    ok, err = order_controller.delete(g.db_session, order_id)
    if err:
        return render_template("fragments/orders_region.html", **_orders_context(E.message(err)))
    return render_template("fragments/orders_region.html", **_orders_context(message=f"Order #{order_id} deleted."))
