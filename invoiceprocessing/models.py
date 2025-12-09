from django.db import models
from django.contrib.auth.models import User
import json

class Invoice(models.Model):
    INVOICE_TYPES = [
        ('Sale Invoice', 'Sale Invoice'),
        ('Retail Invoice', 'Retail Invoice'),
        ('Purchase Invoice', 'Purchase Invoice'),
        ('Credit Note', 'Credit Note'),
        ('Debit Note', 'Debit Note'),
    ]
    
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('processing', 'Processing'),
        ('success', 'Success'),
        ('failed', 'Failed'),
    ]
    
    # Basic invoice information
    invoice_type = models.CharField(max_length=20, choices=INVOICE_TYPES, default='Sale Invoice')
    invoice_date = models.DateField()
    invoice_ref_no = models.CharField(max_length=100, blank=True, null=True)
    invoice_fbr_no = models.CharField(max_length=100, blank=True, null=True)
    
    # Seller information 
    seller_ntn_cnic = models.CharField(max_length=20)
    seller_business_name = models.CharField(max_length=200)
    seller_province = models.CharField(max_length=50)
    seller_address = models.TextField()
    
    # Buyer information
    buyer_ntn_cnic = models.CharField(max_length=20)
    buyer_business_name = models.CharField(max_length=200)
    buyer_province = models.CharField(max_length=50)
    buyer_address = models.TextField()
    BUYER_REGISTRATION_CHOICES = [
        ('Registered', 'Registered'),
        ('Unregistered', 'Unregistered'),
    ]
    
    buyer_registration_type = models.CharField(max_length=20, choices=BUYER_REGISTRATION_CHOICES, default='Registered')

    # Processing information
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    fbr_response = models.JSONField(blank=True, null=True)
    fbr_json_data = models.JSONField(blank=True, null=True)
    error_message = models.TextField(blank=True, null=True)
    
    # File information
    original_file_name = models.CharField(max_length=255)
    file_type = models.CharField(max_length=10)  # xlsx, xls, pdf
    
    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    processed_at = models.DateTimeField(blank=True, null=True)
    
    # User who uploaded
    uploaded_by = models.ForeignKey(User, on_delete=models.CASCADE, null=True, blank=True)
    
    pdf_file = models.FileField(upload_to='invoices/', null=True, blank=True)
    
    class Meta:
        ordering = ['-created_at']
    
    def __str__(self):
        return f"{self.invoice_type} - {self.seller_business_name} to {self.buyer_business_name} ({self.created_at.strftime('%Y-%m-%d')})"

class InvoiceItem(models.Model):
    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name='items')
    
    # Product information
    hs_code = models.CharField(max_length=20)
    product_description = models.TextField()
    uom = models.CharField(max_length=50, default='Numbers, pieces, units')
    quantity = models.DecimalField(max_digits=10, decimal_places=4)
    
    # Financial information
    value_sales_excluding_st = models.DecimalField(max_digits=12, decimal_places=2)
    sales_tax_applicable = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    sales_tax_withheld_at_source = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    extra_tax = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    further_tax = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    fed_payable = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    discount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    
    # Additional fields
    rate = models.CharField(max_length=10, default='18%')
    sale_type = models.CharField(max_length=100, default='Goods at standard rate (default)')
    sro_schedule_no = models.CharField(max_length=50, blank=True, null=True)
    sro_item_serial_no = models.CharField(max_length=50, blank=True, null=True)
    fixed_notified_value_or_retail_price = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    total_values = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    
    def __str__(self):
        return f"{self.product_description} - Qty: {self.quantity}"

class ProcessingLog(models.Model):
    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name='logs')
    action = models.CharField(max_length=100)
    message = models.TextField()
    timestamp = models.DateTimeField(auto_now_add=True)
    success = models.BooleanField(default=True)
    
    class Meta:
        ordering = ['-timestamp']
    
    def __str__(self):
        return f"{self.invoice} - {self.action} ({self.timestamp.strftime('%Y-%m-%d %H:%M')})"
    


