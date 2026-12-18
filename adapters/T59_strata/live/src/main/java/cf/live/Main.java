package cf.live;

import java.io.InputStream;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Properties;

import com.opengamma.strata.basics.currency.Currency;
import com.opengamma.strata.basics.currency.CurrencyAmount;
import com.opengamma.strata.basics.currency.Payment;
import com.opengamma.strata.basics.date.DayCounts;
import com.opengamma.strata.collect.array.DoubleArray;
import com.opengamma.strata.market.ValueType;
import com.opengamma.strata.market.curve.CurveName;
import com.opengamma.strata.market.curve.DefaultCurveMetadata;
import com.opengamma.strata.market.curve.InterpolatedNodalCurve;
import com.opengamma.strata.market.curve.interpolator.CurveInterpolators;
import com.opengamma.strata.market.param.CurrencyParameterSensitivities;
import com.opengamma.strata.market.param.CurrencyParameterSensitivity;
import com.opengamma.strata.market.param.LabelParameterMetadata;
import com.opengamma.strata.market.param.ParameterMetadata;
import com.opengamma.strata.market.sensitivity.PointSensitivities;
import com.opengamma.strata.pricer.DiscountingPaymentPricer;
import com.opengamma.strata.pricer.rate.ImmutableRatesProvider;

/** T59: price fixed cash-flow trades (annual coupons plus principal) on a Strata zero-rate curve and print, per trade
 *  and curve node, the PV and the PV01 to that node (minor units, per basis point): the sensitivity CSV. */
public final class Main {
    static final LocalDate VALUATION = LocalDate.of(2026, 6, 1);

    public static void main(String[] args) throws Exception {
        List<String[]> nodes = new ArrayList<>();
        List<String[]> trades = new ArrayList<>();
        List<String> lines = Files.readAllLines(Path.of(args[0]));
        for (String line : lines.subList(1, lines.size())) {
            if (line.isBlank()) continue;
            String[] f = line.split(",", -1);
            (f[0].equals("node") ? nodes : trades).add(f);
        }
        String curveName = nodes.get(0)[2];
        String curveVersion = nodes.get(0)[7];
        List<ParameterMetadata> meta = new ArrayList<>();
        double[] x = new double[nodes.size()];
        double[] y = new double[nodes.size()];
        for (int i = 0; i < nodes.size(); i++) {
            meta.add(LabelParameterMetadata.of(nodes.get(i)[1]));
            x[i] = Double.parseDouble(nodes.get(i)[3]);
            y[i] = Double.parseDouble(nodes.get(i)[4]);
        }
        InterpolatedNodalCurve curve = InterpolatedNodalCurve.of(
                DefaultCurveMetadata.builder().curveName(CurveName.of(curveName)).xValueType(ValueType.YEAR_FRACTION)
                        .yValueType(ValueType.ZERO_RATE).dayCount(DayCounts.ACT_365F).parameterMetadata(meta).build(),
                DoubleArray.copyOf(x), DoubleArray.copyOf(y), CurveInterpolators.LINEAR);
        ImmutableRatesProvider rates = ImmutableRatesProvider.builder(VALUATION)
                .discountCurve(Currency.EUR, curve).build();
        DiscountingPaymentPricer pricer = DiscountingPaymentPricer.DEFAULT;
        System.out.println("run,trade,curve,marketDataId,rate,curveVersion,conventionVersion,pvMinor,sensitivityMinor");
        for (String[] t : trades) {
            int years = Integer.parseInt(t[3]);
            double notional = Double.parseDouble(t[5]);
            double coupon = Double.parseDouble(t[6]);
            double pv = 0;
            PointSensitivities pts = PointSensitivities.empty();
            for (int k = 1; k <= years; k++) {
                double amount = notional * coupon + (k == years ? notional : 0);
                if (amount == 0) continue;
                Payment p = Payment.of(CurrencyAmount.of(Currency.EUR, amount), VALUATION.plusYears(k));
                pv += pricer.presentValue(p, rates).getAmount();
                pts = pts.combinedWith(pricer.presentValueSensitivity(p, rates).build());
            }
            CurrencyParameterSensitivities s = rates.parameterSensitivity(pts.normalized());
            CurrencyParameterSensitivity cs = s.getSensitivity(CurveName.of(curveName), Currency.EUR);
            Map<String, Double> byNode = new LinkedHashMap<>();
            for (int i = 0; i < cs.getParameterCount(); i++) {
                byNode.put(cs.getParameterMetadata(i).getLabel(), cs.getSensitivity().get(i));
            }
            for (String[] n : nodes) {
                double v = byNode.getOrDefault(n[1], 0.0) * 1e-4;  // per basis point, minor units
                System.out.println("full," + t[1] + "," + curveName + "," + n[1] + "," + n[4] + "," + curveVersion + "," + t[7] + ","
                        + Math.round(pv) + "," + (Math.round(v) == 0 ? 0 : Math.round(v)));
            }
        }
        Properties p = new Properties();
        try (InputStream in = CurveName.class.getResourceAsStream(
                "/META-INF/maven/com.opengamma.strata/strata-market/pom.properties")) {
            if (in != null) p.load(in);
        }
        System.out.println("VERSION " + p.getProperty("version", "unknown"));
    }
}
