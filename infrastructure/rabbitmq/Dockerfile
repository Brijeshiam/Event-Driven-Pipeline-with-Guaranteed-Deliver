FROM rabbitmq:3.12-management-alpine
COPY infrastructure/rabbitmq/definitions.json /etc/rabbitmq/definitions.json
COPY infrastructure/rabbitmq/rabbitmq.conf /etc/rabbitmq/rabbitmq.conf
RUN rabbitmq-plugins enable rabbitmq_prometheus
