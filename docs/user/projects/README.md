# Manage projects

[User documentation](../README.md)

## Open or switch projects

1. [Start KNXplain](../../../README.md#quickstart) and open the address shown in
   your terminal. The project list appears.
2. Choose **Open project** for the project you want. The project opens in
   **Rooms**. A task that needs the bus connects to its configured gateway.
3. To switch projects, use **All projects** and open the other project.
   If a job is running, wait for it to finish before switching.

## Create a project

Without any project, the page shows the **New project** form. Once a project
exists, choose **New project** at the bottom right to open the same form in a
dialog. Enter a name and choose **Create project**. Then choose
**Open project** on the new entry. Use [guided setup](set-up-project.md) to add your
installation and organize it into rooms.

## Open a copy of an existing KNXplain project

Copy the whole project folder into the KNXplain `projects` directory under an
unused name with lowercase letters, digits or hyphens, such as `house-copy`.
Keep `project.json` at the top level of the copied folder. Copying the whole
folder brings along the product files and saved device readings. Reload the
project list to see the copy.

The copy has the original gateway settings. A bus task can connect to the
same installation.
