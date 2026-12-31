# Day-2 is applied by the container in deploy/; this recipe is for local debugging if needed.
apply-main:
    tofu apply -var="automation_client_secret=$(tofu -chdir=init output -raw client_secret)"
