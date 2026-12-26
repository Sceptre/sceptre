from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from sceptre.cli import path_processor
from sceptre.cli.create import create_command
from sceptre.cli.delete import delete_command
from sceptre.cli.launch import launch_command
from sceptre.cli.path_processor import (
    PathProcessor,
    get_registered_processors,
    process_path,
)
from sceptre.cli.update import update_command
from sceptre.exceptions import PathProcessorError


class WildcardProcessor(PathProcessor):
    def can_process(self, path):
        return "*" in path

    def process(self, path, project_path, search_dir, command):
        return "dev", True, ["dev/a.yaml", "dev/b.yaml"]


class NeverProcessor(PathProcessor):
    def can_process(self, path):
        return False


class BrokenProcessor(PathProcessor):
    def can_process(self, path):
        raise RuntimeError("boom")


class CrashingProcessor(PathProcessor):
    def can_process(self, path):
        return True

    def process(self, path, project_path, search_dir, command):
        raise RuntimeError("boom")


class NotAProcessor:
    pass


def make_entry_point(name, returned_class=None, load_error=None):
    entry_point = MagicMock()
    entry_point.name = name
    if load_error:
        entry_point.load.side_effect = load_error
    else:
        entry_point.load.return_value = lambda: returned_class
    return entry_point


def patch_entry_points(*eps):
    mock_eps = MagicMock()
    mock_eps.select.return_value = list(eps)
    return patch.object(path_processor, "entry_points", return_value=mock_eps)


class TestGetRegisteredProcessors:
    def test_returns_empty_when_no_plugins(self):
        with patch_entry_points():
            assert get_registered_processors() == {}

    def test_registers_valid_processor(self):
        with patch_entry_points(make_entry_point("wildcard", WildcardProcessor)):
            assert get_registered_processors() == {"wildcard": WildcardProcessor}

    def test_skips_non_path_processor(self):
        with patch_entry_points(make_entry_point("bad", NotAProcessor)):
            assert get_registered_processors() == {}

    def test_skips_plugin_that_fails_to_load(self):
        with patch_entry_points(
            make_entry_point("broken", load_error=ImportError("nope")),
            make_entry_point("wildcard", WildcardProcessor),
        ):
            assert get_registered_processors() == {"wildcard": WildcardProcessor}


class TestProcessPath:
    def test_returns_path_unchanged_without_plugins(self):
        with patch_entry_points():
            assert process_path("dev/vpc.yaml", "/project") == (
                "dev/vpc.yaml",
                False,
                None,
            )

    def test_returns_path_unchanged_when_no_processor_matches(self):
        with patch_entry_points(make_entry_point("never", NeverProcessor)):
            assert process_path("dev/vpc.yaml", "/project") == (
                "dev/vpc.yaml",
                False,
                None,
            )

    def test_delegates_to_matching_processor(self):
        with patch_entry_points(make_entry_point("wildcard", WildcardProcessor)):
            assert process_path("dev/*.yaml", "/project", "config", "launch") == (
                "dev",
                True,
                ["dev/a.yaml", "dev/b.yaml"],
            )

    @pytest.mark.parametrize("processor", [BrokenProcessor, CrashingProcessor])
    def test_processor_that_raises__aborts_instead_of_using_original_path(
        self, processor
    ):
        with patch_entry_points(
            make_entry_point("broken", processor),
            make_entry_point("wildcard", WildcardProcessor),
        ):
            with pytest.raises(PathProcessorError, match="'broken'.*'dev'.*boom"):
                process_path("dev", "/project")


class TestCliIntegration:
    def test_plugin_result_is_applied_to_delete(self):
        ctx_obj = {
            "project_path": "/project",
            "user_variables": {},
            "options": {},
            "ignore_dependencies": False,
        }
        with patch(
            "sceptre.cli.delete.process_path",
            return_value=("dev", True, ["dev/a.yaml"]),
        ) as mock_process_path, patch(
            "sceptre.cli.delete.SceptreContext"
        ) as mock_context, patch(
            "sceptre.cli.delete.SceptrePlan"
        ) as mock_plan, patch(
            "sceptre.cli.delete.confirmation"
        ) as mock_confirmation:
            mock_plan.return_value.delete.__name__ = "delete"
            CliRunner().invoke(delete_command, ["dev/*.yaml", "--yes"], obj=ctx_obj)

        mock_process_path.assert_called_once_with(
            "dev/*.yaml", "/project", "config", "delete"
        )
        assert mock_confirmation.call_args.args[1] is False
        assert mock_context.call_args.kwargs["command_path"] == "dev"
        assert mock_context.call_args.kwargs["command_stack_paths"] == ["dev/a.yaml"]

    @pytest.mark.parametrize(
        "module,command,args",
        [
            ("create", create_command, ["dev", "--yes"]),
            ("update", update_command, ["dev", "--yes"]),
            ("launch", launch_command, ["dev", "--yes"]),
            ("delete", delete_command, ["dev", "--yes"]),
        ],
    )
    def test_plugin_error_stops_command_before_planning(self, module, command, args):
        ctx_obj = {"project_path": "/project"}
        with patch_entry_points(make_entry_point("crashing", CrashingProcessor)), patch(
            f"sceptre.cli.{module}.SceptreContext"
        ) as mock_context:
            result = CliRunner().invoke(command, args, obj=ctx_obj)

        assert result.exit_code == 1
        assert "'crashing' failed" in result.output
        mock_context.assert_not_called()

    @pytest.mark.parametrize(
        "module,command,args,operation",
        [
            ("create", create_command, [], "create"),
            ("create", create_command, ["my-cs"], "create change set 'my-cs' for"),
            ("update", update_command, [], "update"),
            ("launch", launch_command, [], "launch"),
            ("launch", launch_command, ["--prune"], "launch --prune"),
            ("delete", delete_command, [], "delete"),
        ],
    )
    def test_prompt_shows_original_path_and_command_uses_processed_path(
        self, module, command, args, operation
    ):
        ctx_obj = {"project_path": "/project"}
        with patch_entry_points(make_entry_point("wildcard", WildcardProcessor)), patch(
            f"sceptre.cli.{module}.SceptreContext"
        ) as mock_context, patch(
            f"sceptre.cli.{module}.SceptrePlan"
        ) as mock_plan, patch(
            "sceptre.cli.launch.Launcher.print_operations"
        ):
            mock_plan.return_value.delete.__name__ = "delete"
            result = CliRunner().invoke(
                command, ["dev/*.yaml", *args, "--yes"], obj=ctx_obj, input="n\n"
            )

        assert f"Do you want to {operation} 'dev/*.yaml'" in result.output
        assert result.exit_code == 1
        assert mock_context.call_args.kwargs["command_path"] == "dev"
        assert mock_context.call_args.kwargs["command_stack_paths"] == [
            "dev/a.yaml",
            "dev/b.yaml",
        ]
