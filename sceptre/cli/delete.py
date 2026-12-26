import click

from sceptre.context import SceptreContext
from sceptre.cli.helpers import catch_exceptions
from sceptre.cli.helpers import confirmation
from sceptre.cli.helpers import stack_status_exit_code
from sceptre.cli.path_processor import process_path
from sceptre.plan.plan import SceptrePlan

from colorama import Fore, Style


@click.command(name="delete", short_help="Deletes a stack or a change set.")
@click.argument("path")
@click.argument("change-set-name", required=False)
@click.option("-y", "--yes", is_flag=True, help="Assume yes to all questions.")
@click.pass_context
@catch_exceptions
def delete_command(ctx, path, change_set_name, yes):
    """
    Deletes a stack for a given config PATH. Or if CHANGE_SET_NAME is specified
    deletes a change set for stack in PATH.

    Supports path patterns via installed plugins.
    \f

    :param path: Path to execute command on.
    :type path: str
    :param change_set_name: The name of the change set to use - optional
    :type change_set_name: str
    :param yes: Flag to answer yes to all CLI questions.
    :type yes: bool
    """
    # Process path using registered plugins (e.g., wildcard expansion)
    project_path = ctx.obj.get("project_path")
    command_path, force_confirm, matched_files = process_path(
        path, project_path, "config", "delete"
    )

    # If plugin forces confirmation, override --yes flag
    if force_confirm:
        yes = False

    context = SceptreContext(
        command_path=command_path,
        command_params=ctx.params,
        project_path=ctx.obj.get("project_path"),
        user_variables=ctx.obj.get("user_variables"),
        options=ctx.obj.get("options"),
        ignore_dependencies=ctx.obj.get("ignore_dependencies"),
        full_scan=True,
        command_stack_paths=matched_files,
    )

    plan = SceptrePlan(context)
    plan.resolve(command="delete", reverse=True)

    if change_set_name:
        delete_msg = (
            "The Change Set will be delete on the following stacks, if applicable:\n"
        )
    else:
        delete_msg = "The following stacks, in the following order, will be deleted:\n"

    dependencies = ""
    for stack in plan:
        dependencies += "{}{}{}\n".format(Fore.YELLOW, stack.name, Style.RESET_ALL)

    print(delete_msg + "{}".format(dependencies))

    confirmation(
        plan.delete.__name__, yes, change_set=change_set_name, command_path=path
    )
    if change_set_name:
        plan.delete_change_set(change_set_name)
    else:
        responses = plan.delete()
        exit(stack_status_exit_code(responses.values()))
