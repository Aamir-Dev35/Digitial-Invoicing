import logging
import pandas as pd
import json
import requests
import base64
import os
import re
import pdfplumber
from django.shortcuts import render, get_object_or_404
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.contrib.auth.decorators import login_required
from django.utils import timezone
from django.core.paginator import Paginator
from django.db import transaction
from datetime import datetime
from decimal import Decimal
from .models import Invoice, InvoiceItem, ProcessingLog
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from django.http import HttpResponse, HttpResponseBadRequest
from django.core.files.base import ContentFile

# FBR API Configuration
FBR_API_URL = "https://gw.fbr.gov.pk/di_data/v1/di/postinvoicedata_sb"  # submission url

# FBR_API_URL = "https://gw.fbr.gov.pk/di_data/v1/di/validateinvoicedata_sb" # validation url
FBR_API_KEY = "a8290da4-42df-3557-8ec5-ab3c1a7c76ca" #this is SIZA validation and submission key

logger = logging.getLogger(__name__)

@csrf_exempt
def upload_invoice_file(request):
    if request.method == 'POST' and request.FILES.get('invoice_file'):
        uploaded_file = request.FILES['invoice_file']
        file_extension = os.path.splitext(uploaded_file.name)[1].lower()#splistext split file name and extension into tuple so [1] this is index that get extention
        
        # Create invoice record with required non-null defaults
        invoice = Invoice(
            original_file_name=uploaded_file.name,
            file_type=file_extension[1:],  # Remove the dot
            uploaded_by=request.user if request.user.is_authenticated else None,
            status='processing',
            invoice_date=datetime.now().date(),
            invoice_fbr_no="",
            seller_ntn_cnic="",
            seller_business_name="",
            seller_province="",
            seller_address="",
            buyer_ntn_cnic="",
            buyer_business_name="",
            buyer_province="",
            buyer_address=""
        )
        invoice.save() # save data in inoice model part file inforation
        
        # Log the start of processing
        ProcessingLog.objects.create(
            invoice=invoice,
            action='File Upload',
            message=f'File {uploaded_file.name} uploaded successfully',
            success=True
        )  #  save data in processinglog model part file inforation
        
        try:
            if file_extension == '.pdf':
                # Process PDF file
                fbr_json = convert_pdf_to_fbr_json(uploaded_file, invoice)
            else:
                raise ValueError('Unsupported file format. Please upload Excel or PDF.')
            # elif file_extension in ['.xlsx', '.xls']:
            #     # Read Excel file
            #     df = pd.read_excel(uploaded_file)
            #     fbr_json = convert_excel_to_fbr_json(df, invoice)
            
             
            # Update invoice with extracted data
            invoice.fbr_json_data = fbr_json
            invoice.invoice_type = fbr_json.get('invoiceType', 'Sale Invoice')
            invoice.invoice_date = datetime.strptime(fbr_json.get('invoiceDate', datetime.now().strftime('%Y-%m-%d')), '%Y-%m-%d').date()
            invoice.seller_ntn_cnic = fbr_json.get('sellerNTNCNIC', '')
            invoice.seller_business_name = fbr_json.get('sellerBusinessName', '')
            invoice.seller_province = fbr_json.get('sellerProvince', '')
            invoice.seller_address = fbr_json.get('sellerAddress', '')
            invoice.buyer_ntn_cnic = fbr_json.get('buyerNTNCNIC', '')
            invoice.buyer_business_name = fbr_json.get('buyerBusinessName', '')
            invoice.buyer_province = fbr_json.get('buyerProvince', '')
            invoice.buyer_address = fbr_json.get('buyerAddress', '')
            invoice.buyer_registration_type = fbr_json.get('buyerRegistrationType', '')
            invoice.invoice_ref_no = fbr_json.get('invoiceRefNo', '')
            invoice.save()
            
            # Create invoice items
            create_invoice_items(invoice, fbr_json.get('items', []))
            
            # Send to FBR API
            fbr_response = send_to_fbr_digital_invoice(fbr_json)
            invoice.fbr_response = fbr_response
            invoice.invoice_fbr_no = fbr_response.get('response', {}).get('invoiceNumber', '')
            invoice.status = 'success' if fbr_response.get('status_code') == 200 else 'failed'
            invoice.processed_at = timezone.now()
            invoice.save()
            
            # Log the result
            ProcessingLog.objects.create(
                invoice=invoice,
                action='FBR API Call',
                message=f'FBR API response: {fbr_response}',
                success=invoice.status == 'success'
            )
            
            return JsonResponse({
                'message': 'File processed successfully',
                'invoice_id': invoice.id,
                'status': invoice.status,
                'fbr_json': fbr_json,
                'fbr_response': fbr_response
            })
            
        except Exception as e:
            invoice.status = 'failed'
            invoice.error_message = str(e)
            invoice.processed_at = timezone.now()
            invoice.save()
            
            ProcessingLog.objects.create(
                invoice=invoice,
                action='Processing Error',
                message=f'Error: {str(e)}',
                success=False
            )
            
            return JsonResponse({'error': str(e)})
    
    if request.method == 'POST':
        return JsonResponse({'error': 'No file uploaded. Please select a PDF or Excel file.'}, status=400)
    return render(request, 'invoice.html')

def convert_excel_to_fbr_json(df, invoice):
    """Convert Excel data to FBR JSON format"""
    
    # Map common column names to expected fields
    column_mapping = {
        'seller_ntn': 'sellerNTNCNIC',
        'seller_name': 'sellerBusinessName', 
        'seller_province': 'sellerProvince',
        'seller_address': 'sellerAddress',
        'buyer_ntn': 'buyerNTNCNIC',
        'buyer_name': 'buyerBusinessName',
        'buyer_province': 'buyerProvince', 
        'buyer_address': 'buyerAddress',
        # 'buyer_registration_type': 'buyerRegistrationType',
        'invoice_type': 'invoiceType',
        'scenario_id': 'scenarioId',
        'hs_code': 'hsCode',
        'product_description': 'productDescription',
        'quantity': 'quantity',
        'value': 'valueSalesExcludingST'
    }
    
    # Default values
    fbr_data = {
        "invoiceType": "Sale Invoice",
        "invoiceDate": datetime.now().strftime("%Y-%m-%d"),
        "sellerNTNCNIC": "",
        "sellerBusinessName": "",
        "sellerProvince": "",
        "sellerAddress": "",
        "buyerNTNCNIC": "",
        "buyerBusinessName": "",
        "buyerProvince": "",
        "buyerAddress": "",
        "buyerRegistrationType": "Registered",
        "invoiceRefNo": "",
        "scenarioId": "SN001",
        "items": []
    }
    
    # Extract header information from first row
    if len(df) > 0:
        first_row = df.iloc[0]
        for excel_col, fbr_field in column_mapping.items():
            if excel_col in df.columns:
                fbr_data[fbr_field] = str(first_row[excel_col])
    
    # Process items from Excel rows 
    for index, row in df.iterrows():
        try:
            quantity = float(row.get('quantity', 1))
            value = float(row.get('value', 0))
            sales_tax = value * 0.18  # 18% sales tax
            
            item = {
                "hsCode": str(row.get('hs_code', '')),
                "productDescription": str(row.get('product_description', '')),
                "rate": "1%",
                "uoM": "Packs",
                "quantity": quantity,
                "totalValues": 0.00,
                "valueSalesExcludingST": value,
                "fixedNotifiedValueOrRetailPrice": 0.00,
                "salesTaxApplicable": sales_tax,
                "salesTaxWithheldAtSource": 0.00,
                "extraTax": 0.00,
                "furtherTax": 0.00,
                "sroScheduleNo": "",
                "fedPayable": 0.00,
                "discount": 0.00,
                "saleType": "",
                "sroItemSerialNo": ""
            }
            fbr_data["items"].append(item)
        except (ValueError, TypeError) as e:
            continue  # Skip invalid rows
    
    return fbr_data


def convert_pdf_to_fbr_json(pdf_file, invoice):
    try:
        with pdfplumber.open(pdf_file) as pdf:
            text = ""
            for page in pdf.pages:
                text += page.extract_text() or ""
                # print(text)

        # debug: log first 1000 chars of extracted text
        logger.debug("PDF text extract (first 1000 chars): %s", text[:1000])

        buyerRegistrationType = extract_buyer_registration_type(text)

        if buyerRegistrationType == "Unregistered":
            items = extract_items_Unregistered_from_text(text)
        else:
            items = extract_items_Registered_from_text(text)

        logger.debug("Parsed items: %s", json.dumps(items, default=str))

        fbr_data = {
            "invoiceType": "Sale Invoice",
            "invoiceDate": extract_date_from_text(text),
            "sellerNTNCNIC": "1297589",
            "sellerBusinessName": "Siza International (Private) Limited",
            "sellerProvince": "PUNJAB",
            "sellerAddress": "18.1 KM, Main Ferozepur Road, (Opposite Sufiabad Bus Stop) Lahore",
            "buyerNTNCNIC": extract_buyer_ntn_from_text(text),
            "buyerBusinessName": extract_business_name_from_text(text, "buyer"),
            "buyerProvince": "PUNJAB", # province is not mentioned in pdf so hardcoded
            "buyerAddress": extract_address_from_text(text, "buyer"),
            "buyerRegistrationType": buyerRegistrationType,
            "invoiceRefNo": extract_invoice_ref_from_text(text),
            "scenarioId": "SN005",
            "items": items
        }

        return fbr_data

    except Exception as e:
        logger.exception("Failed to convert PDF to FBR JSON: %s", e)
        return None
# ...existing code...

def extract_items_Registered_from_text(text):
   
    items = []
    

    # Adjusted regex:
    # Product Name, then Base Pack (qty), then several numbers, ending with Rate and Amount
    line_pattern = re.compile(
        r'^\s*\d+\s+(?P<name>[A-Z0-9a-z\s%./-]+?)\s+(?P<base_pack>[\d,]+)\s+\d+\s+\d+\s+\S+\s+[\d,]+\s+(?P<rate>[\d.,]+)\s+(?P<amount>[\d.,]+)',
        re.MULTILINE
    )

    for m in line_pattern.finditer(text):
        name = m.group('name').strip()
        base_pack = Decimal(m.group('base_pack').replace(',', ''))
        rate = Decimal(m.group('rate').replace(',', ''))
        amount = Decimal(m.group('amount').replace(',', ''))
        tax = (amount * Decimal('0.01')).quantize(Decimal('0.01'))
        total = (amount + tax).quantize(Decimal('0.01'))
        # print(name, base_pack, rate, amount, tax, furthertax, taxpayable, total)
        items.append({
            "hsCode": "3004.1090",
            "productDescription": name,
            "rate": "1%",  # Tax rate
            "uoM": "Packs",
            "quantity": float(base_pack),  # from Base Pack
            "totalValues": float(total),
            "valueSalesExcludingST": float(amount),  # from Amount
            "fixedNotifiedValueOrRetailPrice": float(rate),  # from Rate
            "salesTaxApplicable": float(tax),
            "salesTaxWithheldAtSource": 0.00,
            "extraTax": "",
            "furtherTax": 0.00,
            "sroScheduleNo": "EIGHTH SCHEDULE Table 1",
            "fedPayable": float(tax),
            "discount": 0.00,
            "saleType": "Goods at Reduced Rate",
            "sroItemSerialNo": "81"
        })

        

    # fallback: if no matches, try another simple line parse (product name + amount only)
    if not items:
        simple_pattern = re.compile(r'(?P<name>[A-Za-z0-9 \-\&]+)\s+Amount[:\s]*([\d,\.]+)', re.IGNORECASE)
        for sm in simple_pattern.finditer(text):
            name = sm.group(1).strip()
            amount = Decimal(sm.group(2).replace(',', ''))
            tax = (amount * Decimal('0.01')).quantize(Decimal('0.01'))
            total = (amount + tax).quantize(Decimal('0.01'))
            items.append({
                "hsCode": "3004.1090",
                "productDescription": name,
                "rate": "5%",
                "uoM": "Packs",
                "quantity": 1.0,
                "totalValues": float(total),
                "valueSalesExcludingST": float(amount),
                "fixedNotifiedValueOrRetailPrice": float(amount),
                "salesTaxApplicable": float(tax),
                "salesTaxWithheldAtSource": 0.00,
                "extraTax": 0.00,
                "furtherTax": 0.00,
                "sroScheduleNo": "",
                "fedPayable": 0.00,
                "discount": 0.00,
                "saleType": "Goods at Reduced Rate",
                "sroItemSerialNo": "81"
            })

    return items

def extract_items_Unregistered_from_text(text):
   
    items = []
    
    line_pattern = re.compile(
        r'^\s*\d+\s+(?P<name>[A-Z0-9a-z\s%./-]+?)\s+(?P<base_pack>[\d,]+)\s+\d+\s+\d+\s+\S+\s+[\d,]+\s+(?P<rate>[\d.,]+)\s+(?P<amount>[\d.,]+)',
        re.MULTILINE
    )

    for m in line_pattern.finditer(text):
        name = m.group('name').strip()
        base_pack = Decimal(m.group('base_pack').replace(',', ''))
        rate = Decimal(m.group('rate').replace(',', ''))
        amount = Decimal(m.group('amount').replace(',', ''))
        tax = (amount * Decimal('0.01')).quantize(Decimal('0.01'))
        furthertax = (amount * Decimal('0.04')).quantize(Decimal('0.01'))
        total = (amount + tax + furthertax).quantize(Decimal('0.01'))
        # print(name, base_pack, rate, amount, tax, furthertax, taxpayable, total)
        items.append({
            "hsCode": "3004.1090",
            "productDescription": name,
            "rate": "1%",  # Tax rate
            "uoM": "Packs",
            "quantity": float(base_pack),  # from Base Pack
            "totalValues": float(total),
            "valueSalesExcludingST": float(amount),  # from Amount
            "fixedNotifiedValueOrRetailPrice": float(rate),  # from Rate
            "salesTaxApplicable": float(tax),
            "salesTaxWithheldAtSource": 0.00,
            "extraTax": "",
            "furtherTax": float(furthertax),
            "sroScheduleNo": "EIGHTH SCHEDULE Table 1",
            "fedPayable": float(tax),
            "discount": 0.00,
            "saleType": "Goods at Reduced Rate",
            "sroItemSerialNo": "81"
        })

        

    # fallback: if no matches, try another simple line parse (product name + amount only)
    if not items:
        simple_pattern = re.compile(r'(?P<name>[A-Za-z0-9 \-\&]+)\s+Amount[:\s]*([\d,\.]+)', re.IGNORECASE)
        for sm in simple_pattern.finditer(text):
            name = sm.group(1).strip()
            amount = Decimal(sm.group(2).replace(',', ''))
            tax = (amount * Decimal('0.01')).quantize(Decimal('0.01'))
            total = (amount + tax).quantize(Decimal('0.01'))
            items.append({
                "hsCode": "3004.1090",
                "productDescription": name,
                "rate": "5%",
                "uoM": "Packs",
                "quantity": 1.0,
                "totalValues": float(total),
                "valueSalesExcludingST": float(amount),
                "fixedNotifiedValueOrRetailPrice": float(amount),
                "salesTaxApplicable": float(tax),
                "salesTaxWithheldAtSource": 0.00,
                "extraTax": 0.00,
                "furtherTax": 0.00,
                "sroScheduleNo": "",
                "fedPayable": 0.00,
                "discount": 0.00,
                "saleType": "Goods at Reduced Rate",
                "sroItemSerialNo": "81"
            })

    return items

def create_invoice_items(invoice, items_data):
    if not items_data:
        logger.debug("No items to create for invoice id=%s", getattr(invoice, 'id', None))
        return

    created = []
    for it in items_data:
        # Example mapping. Replace below fields with actual InvoiceItem model field names.
        try:
            item = InvoiceItem.objects.create(
                invoice=invoice,
                product_description=it.get('productDescription', '')[:250],
                hs_code=it.get('hsCode', ''),
                uom=it.get('uoM', ''),
                quantity=Decimal(str(it.get('quantity', 0))),
                fixed_notified_value_or_retail_price=Decimal(str(it.get('fixedNotifiedValueOrRetailPrice', 0))),
                value_sales_excluding_st=Decimal(str(it.get('valueSalesExcludingST', 0))),
                sales_tax_applicable=Decimal(str(it.get('salesTaxApplicable', 0))),
                total_values=Decimal(str(it.get('totalValues', 0))),
                further_tax = Decimal(str(it.get('further_tax', 0)))

            )
            created.append(item)# just or debugging which item created or not
        except Exception:
            # if your model field names differ, log and skip
            logger.exception("Failed to create InvoiceItem for invoice=%s item=%s", getattr(invoice, 'id', None), it)
    logger.debug("Created %d invoice items for invoice id=%s", len(created), getattr(invoice, 'id', None))


def send_to_fbr_digital_invoice(fbr_json):
    """Send JSON data to FBR Digital Invoice API with robust timeout, retry and JSON handling."""
    try:
        headers = {
            'Content-Type': 'application/json',
            'Authorization': f'Bearer {FBR_API_KEY}',
            'API-Key': FBR_API_KEY
        }

        # Configure retry logic
        session = requests.Session()
        retries = Retry(
            total=3,
            backoff_factor=2,
            status_forcelist=[500, 502, 503, 504],
        )
        session.mount("https://", HTTPAdapter(max_retries=retries))

        timeout = (30, 120)  # (connect_timeout, read_timeout)

        response = session.post(
            FBR_API_URL,
            headers=headers,
            data=json.dumps(fbr_json),
            timeout=timeout
        )

        resp_text = response.text or ""
        content_type = response.headers.get('Content-Type', '')

        parsed_response = None
        # Try to parse JSON when content-type suggests JSON
        if 'application/json' in content_type.lower():
            try:
                parsed_response = response.json()
            except ValueError:
                # invalid JSON despite header - try json.loads then fallback to raw text
                try:
                    parsed_response = json.loads(resp_text)
                except ValueError:
                    parsed_response = {'raw': resp_text}
        else:
            # Content-Type not JSON; still try to decode as JSON, else return raw text
            try:
                parsed_response = response.json()
            except Exception:
                parsed_response = {'raw': resp_text}

        return {
            'status_code': response.status_code,
            'response': parsed_response
        }

    except requests.exceptions.Timeout:
        return {'error': 'Request timed out. FBR server may be slow or unreachable.'}
    except requests.exceptions.ConnectionError:
        return {'error': 'Connection failed. Please check internet or FBR server status.'}
    except Exception as e:
        return {'error': str(e)}

# PDF text extraction helper functions

def extract_date_from_text(text):
    """
    Extracts the 'Dated :' date (e.g., 'Dated : Friday, February 14, 2025')
    from the PDF text and returns it as a 'YYYY-MM-DD' string.
    """
    # Look for either "Dated :" or "Dated" followed by a date in long format
    match = re.search(r'Dated\s*[:\-]?\s*(\w+,\s+\w+\s+\d{1,2},\s+\d{4})', text, re.IGNORECASE)
    if match:
        date_str = match.group(1).strip()
        try:
            date_obj = datetime.strptime(date_str, "%A, %B %d, %Y").date()
            return date_obj.strftime("%Y-%m-%d")  # Convert to standard string
        except ValueError:
            pass

    # Fallback: try a shorter date like "9/30/25" if present
    match_short = re.search(r'Dated\s*[:\-]?\s*(\d{1,2}/\d{1,2}/\d{2,4})', text, re.IGNORECASE)
    if match_short:
        date_str = match_short.group(1)
        for fmt in ("%m/%d/%y", "%m/%d/%Y"):
            try:
                date_obj = datetime.strptime(date_str, fmt).date()
                return date_obj.strftime("%Y-%m-%d")
            except ValueError:
                continue

    # Default fallback: today’s date if nothing found
    return datetime.now().strftime("%Y-%m-%d")

def extract_buyer_ntn_from_text(text):
    """
    Extract buyer NTN/CNIC number only from the 'Customer Name' line in invoice text.
    Returns the part before any hyphen or slash.
    Example:
        "Customer Name: SIDDIQUI PHARMA NTN/CNIC: 4036118-7" -> "4036118"
    """
    # Find the line containing 'Customer Name'
    pattern = r'Customer\s*Name[:\s]*[^\n\r]*?(?:NTN/CNIC|NTN|CNIC)[:\s#]*([0-9A-Za-z\-/]+)'
    match = re.search(pattern, text, re.IGNORECASE)
    if not match:
        return ""
    
    raw = match.group(1).strip()
    # Take part before first hyphen or slash
    base = re.split(r'[-/]', raw)[0].strip()
    # Keep digits only
    digits = re.sub(r'\D', '', base)
    return digits if digits else base


def extract_business_name_from_text(text, party_type):
    """Extract business name and remove any appended NTN/CNIC or STRN fragments."""
    if party_type == "buyer":
        pattern = r'Customer\s*Name[:\s]*([^\n\r]+)'
    else:
        pattern = r'Seller\s*(?:Name|BusinessName)[:\s]*([^\n\r]+)'

    match = re.search(pattern, text, re.IGNORECASE)
    if not match:
        return ""

    name = match.group(1).strip()

    # Remove common NTN/CNIC patterns that may be appended to the name
    name = re.sub(r'\bNTN(?:/CNIC)?[:#]?\s*[\d-]+\b', '', name, flags=re.IGNORECASE)
    name = re.sub(r'\(NTN[:#]?\s*[\d-]+\)', '', name, flags=re.IGNORECASE)
    name = re.sub(r'\bCNIC[:#]?\s*[\d-]+\b', '', name, flags=re.IGNORECASE)

    # Remove any stray STRN mention if accidentally in name
    name = re.sub(r'\bSTRN[:#]?\s*\S*', '', name, flags=re.IGNORECASE)

    # Clean up extra punctuation/whitespace
    name = re.sub(r'[\s,/-]+$', '', name).strip()

    return name


def extract_address_from_text(text, party_type):
    """Extract address and strip any trailing STRN fragment like '... STRN #: Registered'."""
    if party_type == "buyer":
        pattern = r'Customer\s*Address[:\s]*([^\n\r]+)'
    else:
        pattern = r'Seller\s*Address[:\s]*([^\n\r]+)'

    match = re.search(pattern, text, re.IGNORECASE)
    if not match:
        return ""

    address = match.group(1).strip()

    # Remove STRN fragments and following words up to punctuation/newline.
    # Example to remove: "Muzaffargarh Road, Alipur. STRN #: Registered"
    address = re.sub(r'(\.?\s*STRN[:#]?\s*[^,;\n\.]+)', '', address, flags=re.IGNORECASE)

    # Also remove any leftover 'STRN' shorthand
    address = re.sub(r'\bSTRN[:#]?\s*\S*', '', address, flags=re.IGNORECASE)

    # Trim trailing punctuation/whitespace
    address = address.strip(" .,-")

    return address


def extract_buyer_registration_type(text):
    """Return registration type based on STRN marker (e.g. Registered / Unregistered)."""
    match = re.search(r'STRN[:#]?\s*[:#]?\s*([A-Za-z]+)', text, re.IGNORECASE)
    if match:
        return match.group(1).strip().capitalize()
    # fallback: if explicit phrase present
    if re.search(r'\bRegistered\b', text, re.IGNORECASE):
        return "Registered"
    if re.search(r'\bUn-?registered\b', text, re.IGNORECASE):
        return "Unregistered"
    return "Registered"

def extract_invoice_ref_from_text(text):
    """Extract invoice reference number from PDF text"""
    patterns = [
        r'Invoice[:\s#]*([A-Z0-9-]+)',
        r'Ref[:\s#]*([A-Z0-9-]+)',
        r'No[:\s#]*([A-Z0-9-]+)'
    ]
    
    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            return match.group(1)
    return ""
def extract_province_from_text(text, party_type):
    """Extract province from PDF text"""
    provinces = ['SINDH', 'PUNJAB', 'BALOCHISTAN', 'KPK', 'GILGIT-BALTISTAN', 'AJK']
    for province in provinces:
        if province.lower() in text.lower():
            return province
    return ""


def extract_invoice_ref_from_text(text):
    """Extract invoice reference number from PDF text"""
    pattern = r'Invoice\s*#[:\s]*([A-Z0-9-]+)'
    match = re.search(pattern, text, re.IGNORECASE)
    return match.group(1) if match else ""



def invoice_list(request):
    """Display list of all invoices"""
    invoices = Invoice.objects.all()
    paginator = Paginator(invoices, 20)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)
    
    return render(request, 'invoice_list.html', {'page_obj': page_obj})

def invoice_detail(request, invoice_id):
    """Display detailed view of a specific invoice"""
    invoice = get_object_or_404(Invoice, id=invoice_id)
    return render(request, 'invoice_detail.html', {'invoice': invoice})

def home(request):  
    return render(request, 'invoice.html')


@csrf_exempt
def fbr_webhook(request):
    # endpoint to receive JSON from FBR, example payload: {"invoice_id":123,"pdf_base64":"JVBERi0x..."}
    if request.method != 'POST':
        return HttpResponseBadRequest("POST only")
    try:
        data = json.loads(request.body)
        inv = Invoice.objects.get(pk=data.get("invoice_id"))
    except Exception:
        return HttpResponseBadRequest("invalid payload or invoice not found")

    pdf_b64 = data.get("pdf_base64")
    if pdf_b64:
        inv.pdf_file.save(f"invoice_{inv.id}.pdf", ContentFile(base64.b64decode(pdf_b64)))
        inv.status = "success"
        inv.save()
    # If FBR instead returns qr_payload or qr_image_url, handle accordingly (see utils)
    return HttpResponse(status=200)