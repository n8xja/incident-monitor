# Branding files

Put your logo and icon files in this folder. Nothing here is committed to git except this note.

- Allowed types: `.png`, `.jpg`, `.jpeg`, `.webp`, `.svg`. Up to 2 MB each.
- File names: letters, digits, dots, dashes and underscores only, e.g. `logo.png`.
- Then, on **Admin > Settings > Branding**, type the file name in **Logo file** or **Icon**.

A logo about 40 pixels tall looks best in the header. If a file is missing or can't be read, the page simply
shows the icon instead; nothing breaks.

The files must be readable by the containers. After copying one in, run:

```
chmod 644 branding/*
```
