from django.urls import path

from . import views

PREFIX = "tickets/"
app_name = "tickets"

urlpatterns = [
    path("", views.TicketInboxView.as_view(), name="list"),
    path("batch/", views.TicketBatchView.as_view(), name="batch"),
    path("new/", views.TicketCreateView.as_view(), name="create"),
    path("attachments/<uuid:pk>/", views.AttachmentView.as_view(), name="attachment"),
    path("<str:number>/", views.TicketDetailView.as_view(), name="detail"),
    path("<str:number>/workbench/", views.WorkbenchPartView.as_view(), name="workbench"),
    path("<str:number>/classify/", views.ClassifyView.as_view(), name="classify"),
    path("<str:number>/assign/", views.AssignView.as_view(), name="assign"),
    path("<str:number>/ai/review/", views.AIReviewView.as_view(), name="ai-review"),
    path("<str:number>/ai/rerun/", views.AIRerunView.as_view(), name="ai-rerun"),
    path("<str:number>/request-approval/", views.RequestApprovalView.as_view(), name="request-approval"),
    path("<str:number>/approve/", views.ApproveView.as_view(), name="approve"),
    path("<str:number>/reject/", views.RejectView.as_view(), name="reject"),
    path("<str:number>/request-info/", views.RequestInfoView.as_view(), name="request-info"),
    path("<str:number>/close/", views.CloseView.as_view(), name="close"),
    path("<str:number>/reply/", views.ReplyView.as_view(), name="reply"),
    path("<str:number>/reply-draft/", views.ReplyDraftView.as_view(), name="reply-draft"),
    path("<str:number>/exchange-sku/", views.ExchangeSkuView.as_view(), name="exchange-sku"),
    path("<str:number>/refund/", views.RefundView.as_view(), name="refund"),
    path("<str:number>/refund/approve/", views.RefundApproveView.as_view(), name="refund-approve"),
    path("<str:number>/refund/reject/", views.RefundRejectView.as_view(), name="refund-reject"),
    path("<str:number>/close-note/", views.CloseWithNoteView.as_view(), name="close-note"),
]
