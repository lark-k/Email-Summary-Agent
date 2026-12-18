-- Synthetic customers for isolated integration checks.
INSERT INTO tb_organization (organization_id, company_name, email_address, country, type, is_active)
VALUES ('lab-customer', 'Northwind Lab', 'ada@northwind.test', 'US', '["Customer"]', 1);
INSERT INTO tb_contact (contact_id, organization_id, contact_first_name, contact_last_name, email_address, is_primary)
VALUES ('lab-contact','lab-customer','Ada','Ng','ada@northwind.test',1);
INSERT INTO tb_product (product_id, product_name, version, is_active, added_date)
VALUES ('lab-product','Lab Desktop','1.0',1,sysdate);
INSERT INTO tb_desktop_license
(license_id, organization_id, product_id, license_key, company_name, product_name, version, status,
license_type, license_key_type, expiration_date, purchase_amount, creation_date, regions, chronicle_id)
VALUES ('lab-license','lab-customer','lab-product','LAB-KEY-001','Northwind Lab','Lab Desktop','1.0',1,
'0','0',DATE '2030-05-31',1,sysdate,'["US"]','lab-license');
INSERT INTO tb_serial_number
(serial_number_id, serial_number, license_id, added_date, status,bind_email,chronicle_id)
VALUES ('lab-serial','LAB-SERIAL-001','lab-license',sysdate,1,'ada@northwind.test','lab-serial');
