FROM radar-agent-local:0.2.0-multi-compat-reader-fix
USER root
COPY radar5/ /usr/local/lib/python3.12/site-packages/radar5/
COPY --chown=radar:radar compat/connector.py /opt/radar/compat/connector.py
USER radar
WORKDIR /opt/radar
RUN python -c "from radar5.business_agent import CandidatePreflight; from compat.connector import Session; from compat.store import Store; assert all(hasattr(Store, name) for name in ('available_calls', 'reserve_calls')); assert hasattr(Session, 'record_candidate')" \
    && python -m unittest discover -s tests -v
