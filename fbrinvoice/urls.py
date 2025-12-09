from django.contrib import admin
from django.urls import path
from invoiceprocessing.views import home, upload_invoice_file, invoice_list, invoice_detail
from invoiceprocessing import views
urlpatterns = [
    path('admin/', admin.site.urls),
    path('', home, name='home'),
    path('upload-invoice/', upload_invoice_file, name='upload_invoice'),
    path('invoices/', invoice_list, name='invoice_list'),
    path('invoices/<int:invoice_id>/', invoice_detail, name='invoice_detail'),
    # path('fbr/webhook/', views.fbr_webhook, name='fbr_webhook'),
]
