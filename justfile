# Day-2 is CI-only; this recipe is for local debugging if needed.
# CI still passes the secret via TF_VAR_automation_client_secret.
apply-main:
    tofu apply -var="automation_client_secret=$(tofu -chdir=init output -raw client_secret)"
