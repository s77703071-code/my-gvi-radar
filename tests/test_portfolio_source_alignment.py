from unittest import TestCase
from unittest.mock import Mock, patch

from ops.portfolio_migration_preflight import compare_exports
from zhengxu import legacy_portfolio_view, workbench


def example(symbol, quantity=1):
    return dict(symbol=symbol, asset_type="stock", currency="TWD", quantity=quantity)


def export(positions):
    return dict(schema_version=1, positions=positions, snapshots=[], settings={})


class PortfolioSourceAlignment(TestCase):
    def test_cloud_route_cannot_silently_read_or_edit_legacy(self):
        account = {"id": 17}
        open_chart = Mock()
        with patch.object(legacy_portfolio_view, "st") as st, patch.object(
            legacy_portfolio_view, "_is_portfolio_pilot", return_value=True
        ), patch.object(legacy_portfolio_view, "_render_portfolio_pilot") as cloud, patch.object(
            legacy_portfolio_view, "_export_portfolio"
        ) as legacy:
            st.button.return_value = False
            legacy_portfolio_view.render_legacy_portfolio(Mock(), account, open_chart=open_chart)
            cloud.assert_called_once_with(account, open_chart=open_chart)
            legacy.assert_not_called()
            st.radio.assert_not_called()

    def test_workbench_uses_same_cloud_reader(self):
        account = {"id": 17}
        with patch.object(workbench, "st"), patch.object(
            workbench, "_read_portfolio_pilot", return_value={"positions": []}
        ) as cloud, patch.object(workbench, "_read_legacy_positions") as legacy:
            workbench._render_workbench_portfolio_summary(account, True)
            cloud.assert_called_once_with(account)
            legacy.assert_not_called()

    def test_preflight_counts_without_suggesting_overwrite(self):
        result = compare_exports(export([example("A"), example("B"), example("C"), example("C")]),
                                 export([example("A", 2), example("D")]))
        self.assertEqual(result["positions"], dict(legacy_only=1, cloud_only=1, matched=0, conflict=1, ambiguous=1))
        self.assertFalse(result["ownership_verified"])
        self.assertFalse(result["ledger_changed"])
