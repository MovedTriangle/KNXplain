# Add manufacturer files to a project

[User documentation](../README.md)

Use the manufacturer's `.knxprod` for the application version installed on
your device. This file tells KNXplain which parameters and communication
objects the device has.

1. Open **Project → Product data** and choose **Upload files**.
2. Select the `.knxprod` files for your devices and choose **Upload**. Check the
   result shown for each file.
3. To add devices to the project, continue to **Bus → Bus search** with your
   gateway connected. You can check the product and reading for an adopted
   device under **Rooms → Devices**.

If a device still lacks product data, check the manufacturer, product model
and application version. A newer file for the same model can describe a
different set of parameters. For `.vd4` or `.vd5` files,
[convert the older product file](legacy-products.md) before uploading.

## Add a manual

On the same page, choose **Add file** beside a product to upload its PDF
manual and choose **Upload**. If you use **Upload files** at the top of the page, review the
suggested products and choose **Save assignment**. The assigned manual can
appear in the help for a device parameter.
