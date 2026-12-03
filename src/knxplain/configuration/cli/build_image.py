"""Build or recheck an offline image candidate. Never connects to the KNX bus."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import zipfile


from knxplain.products.application import Application
from knxplain.configuration.image import build_image, verify_image
from knxplain.products.database import xml_database
from knxplain.configuration.archive import package_image, verify_archive


def save_outputs(parser,args,image,bundle):
    if args.output is None:parser.error('--output is required to build.')
    if args.bundle and args.bundle.resolve() == args.output.resolve():
        parser.error('Candidate and archive need separate target files.')
    if args.output.exists() or args.bundle and args.bundle.exists():
        parser.error('The target file already exists; nothing was overwritten.')
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with args.output.open('x', encoding='utf-8') as output:
        json.dump(image, output, ensure_ascii=False, indent=2)
        output.write('\n')
    if bundle is not None:
        args.bundle.parent.mkdir(parents=True,exist_ok=True)
        with args.bundle.open('xb') as output:output.write(bundle)


def refuse_project_secure_links(parser, app, table_configuration, project):
    from knxplain.configuration.tables import TableConfigurationError, refuse_secure_group_links, secure_group_addresses
    from knxplain.projects.format import read_project
    try:
        refuse_secure_group_links(app, table_configuration.get('links', []),
                                  secure_group_addresses(read_project(project)['group_addresses']))
    except TableConfigurationError as error:
        parser.error(str(error))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Reading or offline candidate to check")
    parser.add_argument("--product", type=Path)
    parser.add_argument('--generation-mode',choices=['capture','product-project'],default='capture')
    parser.add_argument('--application',help='Explicit product application to rebuild from project values')
    parser.add_argument('--text-encoding',choices=['ascii','utf-8','cp1252','iso-8859-1'])
    parser.add_argument(
        '--table-configuration', type=Path, help='JSON with the complete target state of links and flags (System B)'
    )
    parser.add_argument(
        '--project', type=Path, help='Project: linked data_secure group addresses block the table rebuild'
    )
    parser.add_argument("--device")
    parser.add_argument("--parameters", type=Path, help="JSON: reference ID -> wanted string value")
    parser.add_argument("--load-context", type=Path, help="JSON with explicitly chosen download options")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--verify", action="store_true")
    parser.add_argument(
        "--bundle",
        type=Path,
        help="Save a checked ZIP with the product and the source context (reading or project values)",
    )
    args = parser.parse_args()
    if args.generation_mode=='product-project':
        from knxplain.configuration.project_image import build_project_image,verify_project_image
        from knxplain.configuration.archive import package_project_image,verify_project_archive
        if args.verify and zipfile.is_zipfile(args.source):
            verify_project_archive(args.source.read_bytes())
            print('Product/project archive reproduced; no device reading or write approval.')
            return
        if args.product is None:parser.error('--product is required to rebuild from the project.')
        data=json.loads(args.source.read_text())
        application=data.get('application') if args.verify else args.application
        if not application:parser.error('--application is required to rebuild from the project.')
        app=Application.load(args.product,application)
        if app is None:parser.error('Product application not found.')
        product_bytes=xml_database(args.product).read_bytes();checksum=hashlib.sha256(product_bytes).hexdigest()
        if args.verify:
            verify_project_image(app, data, product_sha256=checksum)
            print('Product/project candidate reproduced; no write approval.')
            return
        if args.parameters or args.table_configuration:
            parser.error('Project values are in source; tables need their own format contract.')
        image=build_project_image(app,data,product_sha256=checksum,text_encoding=args.text_encoding,
            load_context=json.loads(args.load_context.read_text()) if args.load_context else None)
        bundle=package_project_image(image,product_bytes) if args.bundle else None
        save_outputs(parser,args,image,bundle)
        print(
            f"Product/project candidate: {args.output}; "
            f"{len(image['blockers'])} open project prerequisites; no synthetic reading."
        )
        return
    if args.verify and zipfile.is_zipfile(args.source):
        result = verify_archive(args.source.read_bytes())
        if args.device and args.device != result["address"]:
            parser.error("The archive belongs to another device address.")
        print("Offline archive including the embedded product file checked; restore approval: no.")
        return
    if args.product is None or args.device is None:
        parser.error("--product and --device are required for JSON candidates.")
    data = json.loads(args.source.read_text())
    snapshot = data["source_snapshot"] if args.verify else data.get("snapshot", data)
    app = Application.load(args.product, snapshot["application"])
    if app is None:
        parser.error("No matching application in the product file.")
    checksum = hashlib.sha256(xml_database(args.product).read_bytes()).hexdigest()
    if args.verify:
        verify_image(app, data, address=args.device, product_sha256=checksum)
        print("Offline candidate reproduced from raw data; download/restore approval: no.")
        return
    if args.output is None:
        parser.error("--output is required to build.")
    parameters = json.loads(args.parameters.read_text()) if args.parameters else {}
    load_context = json.loads(args.load_context.read_text()) if args.load_context else None
    if args.text_encoding:
        if load_context and load_context.get('text_encoding',args.text_encoding)!=args.text_encoding:
            parser.error('Conflicting text encodings.')
        load_context={**(load_context or {}),'text_encoding':args.text_encoding}
    table_configuration = json.loads(args.table_configuration.read_text()) if args.table_configuration else None
    if table_configuration is not None and args.project is not None:
        refuse_project_secure_links(parser, app, table_configuration, args.project)
    image = build_image(
        app,
        snapshot,
        parameters,
        address=args.device,
        product_sha256=checksum,
        load_context=load_context,
        table_configuration=table_configuration,
    )
    verify_image(app, image, address=args.device, product_sha256=checksum)
    bundle = (
        package_image(image, xml_database(args.product).read_bytes(), args.source.read_bytes()) if args.bundle else None
    )
    save_outputs(parser,args,image,bundle)
    plan = image['bound_load_plan']
    print(
        f"Offline candidate checked: {args.output}; {plan['style']}, {len(plan['operations'])} load instructions; "
        f"{len(image['blockers'])} open image proofs and "
        f"{len(plan['blockers'])} open load proofs, no executable download."
    )


if __name__ == "__main__":
    main()
